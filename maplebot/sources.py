"""Read-only external sources. Never send a Nexon key to the poster host."""
import asyncio
import re
import time
from datetime import datetime
import aiohttp
from .inspection import URL as INSPECTIONS, inspections
from .core import (KST, parse_time, select_sunday, poster_urls, official_page, patch_groups,
                   patch_headings, event_status, sunday_links, sunday_article)

MAPLESTATUS="https://maplestatus.info/api/games/maplestory/korea/worlds/servers"
NEXON="https://open.api.nexon.com/maplestory/v1"
class SourceError(RuntimeError):
    """Safe diagnostic, never include request headers, URLs or raw bodies."""


class RateLimited(SourceError):
    """Nexon returned 429 or its shared cooldown is still active."""


class Sources:
    def __init__(self,session,key,store):
        self.session=session; self.key=key; self.store=store
        self.events_cache=None
        self.events_lock=asyncio.Lock()
        self.api_lock=asyncio.Lock()
        self.next_request=0
        self.delay=0

    def reserve_request(self):
        if self.store is None:
            return
        now=time.time()
        with self.store.db as db:
            db.execute("CREATE TABLE IF NOT EXISTS nexon_requests(at REAL)")
            db.execute("DELETE FROM nexon_requests WHERE at<=?",(now-86400,))
            if db.execute("SELECT COUNT(*) FROM nexon_requests").fetchone()[0]>=950:
                raise SourceError("Nexon 최근 24시간 요청 예산 소진 (950회)")
            db.execute("INSERT INTO nexon_requests VALUES(?)",(now,))

    async def json(self,url,headers=None,params=None):
        if not url.startswith(NEXON+"/"):
            return await self._json(url,headers,params)
        async with self.api_lock:
            wait=self.next_request-time.monotonic()
            if wait>0 and self.delay:
                raise RateLimited(f"Nexon 429 재시도 대기 {int(wait)+1}초")
            if wait>0:
                await asyncio.sleep(wait)
            self.reserve_request()
            self.next_request=time.monotonic()+0.26
            return await self._json(url,headers,params)

    async def _json(self,url,headers=None,params=None):
        async with self.session.get(url,headers=headers,params=params,allow_redirects=False) as r:
            if url.startswith(NEXON+"/"):
                if r.status==429:
                    self.delay=min(3600,max(300,self.delay*2))
                    retry=getattr(r,"headers",{}).get("Retry-After")
                    if isinstance(retry,str) and re.fullmatch("[0-9]{1,8}",retry):
                        self.delay=max(self.delay,int(retry))
                    self.next_request=time.monotonic()+self.delay
                else:
                    self.delay=0
            if r.status!=200:
                detail=f"HTTP {r.status}"
                if url.startswith(NEXON+"/"):
                    detail="Nexon "+detail
                    try:
                        body=await r.json(content_type=None)
                        code=body["error"]["name"]
                        if isinstance(code,str) and re.fullmatch(r"OPENAPI[0-9]{3,5}",code):
                            detail+=" "+code
                    except (aiohttp.ClientError,TimeoutError,ValueError,KeyError,TypeError,AttributeError):
                        pass
                if r.status==429 and url.startswith(NEXON+"/"):
                    raise RateLimited(detail)
                raise SourceError(detail)
            return await r.json(content_type=None)
    async def nexon(self,path):
        if not self.key: raise SourceError("NEXON_API_KEY 미설정")
        return await self.json(f"{NEXON}/{path}",{"x-nxopen-api-key":self.key})
    async def events(self,force=False):
        async with self.events_lock:
            now=datetime.now(KST)
            # Share only near-simultaneous Sunday and event polls.
            if not force and self.events_cache and (now-self.events_cache[0]).total_seconds()<60:
                return self.events_cache[1]
            rows=self.rows(await self.nexon("notice-event"),"event_notice")
            self.events_cache=(now,rows)
            return rows
    @staticmethod
    def rows(obj,key):
        if not isinstance(obj,dict) or not isinstance(obj.get(key),list):
            raise ValueError(f"{key} 응답 형식 오류")
        if any(not isinstance(x,dict) for x in obj[key]): raise ValueError("공지 형식 오류")
        return obj[key]
    async def posters(self,row):
        # Official detail API may provide HTML; fallback to the article itself.
        if row.get("notice_id") is not None and self.key:
            try:
                detail=await self.json(f"{NEXON}/notice-event/detail",
                    {"x-nxopen-api-key":self.key},params={"notice_id":row["notice_id"]})
                images=poster_urls(detail.get("contents",""))
                if images: return images
            except (aiohttp.ClientError,SourceError,ValueError,TimeoutError,AttributeError): pass
        url=row.get("url")
        if not official_page(url): return []
        async with self.session.get(url,allow_redirects=False) as r:
            if r.status!=200: raise RuntimeError(f"포스터 페이지 HTTP {r.status}")
            return poster_urls(await r.text(),article_only=True)
    async def patch_details(self,row):
        # API key is only sent to the official Open API host. The article URL
        # is public and fetched without credentials if API detail is unavailable.
        if row.get("notice_id") is not None:
            try:
                detail=await asyncio.wait_for(self.json(f"{NEXON}/notice-update/detail",
                    {"x-nxopen-api-key":self.key},params={"notice_id":row["notice_id"]}),timeout=8)
                if isinstance(detail,dict):
                    headings=patch_headings(detail.get("contents",""))
                    if headings: return headings
            except (aiohttp.ClientError,RuntimeError,ValueError,TimeoutError): pass
        url=row.get("url")
        if not official_page(url): return []
        try:
            async def article():
                async with self.session.get(url,allow_redirects=False) as r:
                    if r.status==200:
                        return patch_headings(await r.text(),article_only=True)
                return []
            return await asyncio.wait_for(article(),timeout=8)
        except (aiohttp.ClientError,ValueError,TimeoutError): pass
        return []
    async def updates(self):
        rows=self.rows(await self.nexon("notice-update"),"update_notice")
        groups=patch_groups(rows)
        if not groups: return rows
        saved=self.store.get_snapshot("update")
        previous={r.get("notice_id"):r for r in saved[0]} if saved and isinstance(saved[0],list) else {}
        semaphore=asyncio.Semaphore(3)
        async def enrich(row,latest):
            cached=previous.get(row.get("notice_id"),{})
            # Older patch headings already fetched can be reused if list metadata agrees.
            if not latest and cached.get("headings") and not cached.get("headings_stale") and cached.get("date")==row.get("date") and cached.get("title")==row.get("title"):
                return {**row,"headings":cached["headings"]}
            async with semaphore:
                headings=await self.patch_details(row)
            if headings: return {**row,"headings":headings}
            if cached.get("headings") and cached.get("date")==row.get("date") and cached.get("title")==row.get("title"):
                return {**row,"headings":cached["headings"],"headings_stale":True}
            return {**row,"headings":[]}
        tasks=[enrich(row,i==0) for i,(_,notices) in enumerate(groups) for row in notices]
        return await asyncio.gather(*tasks)
    async def official_sunday(self,section):
        # Search the official event listing; newest entries are first.
        # Use the article's explicit period, never an assumed time.
        url=f"https://maplestory.nexon.com/News/Event/{section}"
        async with self.session.get(url,params={"search":"썬데이"},allow_redirects=False) as r:
            if r.status!=200: raise RuntimeError(f"썬데이 목록 HTTP {r.status}")
            links=sunday_links(await r.text(),section)
        if not links: return None
        title,url=links[0]
        async with self.session.get(url,allow_redirects=False) as r:
            if r.status!=200: raise RuntimeError(f"썬데이 공지 HTTP {r.status}")
            html=await r.text()
        return {"event":sunday_article(html,title,url),"images":poster_urls(html,article_only=True)}

    async def maintenance(self):
        try:
            return self.rows(await self.nexon("notice"),"notice")
        except (SourceError,aiohttp.ClientError,TimeoutError,ValueError) as api_error:
            try:
                async with self.session.get(INSPECTIONS,allow_redirects=False) as response:
                    if response.status!=200:
                        raise SourceError(f"공식 홈페이지 HTTP {response.status}")
                    rows=inspections(await response.text())
            except (SourceError,aiohttp.ClientError,TimeoutError,ValueError) as web_error:
                api=str(api_error) if isinstance(api_error,SourceError) else type(api_error).__name__
                web=str(web_error) if isinstance(web_error,SourceError) else type(web_error).__name__
                raise SourceError(f"{api} · 점검 홈페이지 조회 실패 ({web})") from web_error
            # Reuse the URL and precise posting time of a previously known notice.
            saved=self.store.get_snapshot("maintenance") if self.store else None
            if saved:
                known={str(item.get("notice_id")): item for item in saved[0]}
                for row in rows:
                    old=known.get(str(row["notice_id"]))
                    if old:
                        if old.get("url") and official_page(old["url"]):
                            row["url"]=old["url"]
                        if parse_time(old.get("date")):
                            row["date"]=old["date"]
            return rows

    async def inspection_details(self,rows,force):
        from .boards import ranked_maintenance, maintenance_notice_url
        from .inspection import details
        ranked=ranked_maintenance(rows,datetime.now(KST))
        if not ranked: return
        row=ranked[0][0]
        url=maintenance_notice_url(row)
        if not url: return
        old=self.store.get_snapshot("maintenance") if self.store else None
        previous=next((r for r in old[0] if r.get("url")==url and r.get("title")==row.get("title")),None) if old else None
        if previous and previous.get("_details"):
            row["_details"]=previous["_details"]
            if not force and time.time()-previous.get("_read_at",0)<1800:
                row["_read_at"]=previous["_read_at"]
                return
        try:
            async with self.session.get(url,allow_redirects=False,timeout=8) as response:
                if response.status!=200: return
                data=details(await response.text())
                if any(data.values()):
                    row.update(_details=data,_read_at=time.time())
        except (aiohttp.ClientError,ValueError,TimeoutError):
            pass

    async def fetch(self,kind,force=False):
        if kind=="now":
            from .now_community import fetch_combined_now
            return await fetch_combined_now(self.session)
        if kind=="server": return await self.json(MAPLESTATUS)
        if kind=="maintenance":
            rows=await self.maintenance()
            await self.inspection_details(rows,force)
            return rows
        if kind=="update": return await self.updates()
        if kind=="event": return await self.events(force)
        if kind!="sunday": raise ValueError(kind)
        api_error=None
        try:
            rows=await self.events(force)
        except (aiohttp.ClientError,RuntimeError,ValueError,TimeoutError) as exc:
            rows=[]; api_error=exc
        now=datetime.now(KST)
        row=select_sunday(rows,now)
        old=self.store.get_snapshot("sunday")
        if old and (not old[0].get("event") or not old[0].get("images")): old=None
        if row is None or event_status(row,now) not in {"진행 중","진행 예정"}:
            # A new installation has no previous snapshot. Search official
            # current and closed listings if the API lacks an active Sunday.
            results=await asyncio.gather(self.official_sunday("Ongoing"),self.official_sunday("Closed"),return_exceptions=True)
            public=[result for result in results if isinstance(result,dict)]
            errors=[result for result in results if isinstance(result,Exception)]
            if row is None and not public and errors: raise errors[0]
            if row is None and not public and api_error: raise api_error
            candidates=public+([{"event":row,"images":None}] if row else [])
            if old and old[0].get("event"): candidates.append(old[0])
            selected=select_sunday([p["event"] for p in candidates],now)
            if selected is None: return {"event":None,"images":[]}
            chosen=next(p for p in candidates if p["event"] is selected)
            # Keep the same article link when the listing moves to Closed.
            if old and selected.get("notice_id") and selected.get("notice_id")==old[0]["event"].get("notice_id"):
                if chosen["images"]==old[0]["images"] and all(
                    parse_time(selected.get(k))==parse_time(old[0]["event"].get(k))
                    for k in ("date_event_start","date_event_end")
                ):
                    return old[0]
            if chosen["images"] is not None:
                if not chosen["images"] and old: return old[0]
                return chosen
            row=selected
        try:
            images=await self.posters(row)
        except (aiohttp.ClientError,RuntimeError,ValueError,TimeoutError):
            images=[]
        if not images and old: return old[0]
        return {"event":row,"images":images}
