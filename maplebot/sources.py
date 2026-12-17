"""Read-only external sources. Never send a Nexon key to the poster host."""
import asyncio
from datetime import datetime
import aiohttp
from .core import KST, INTERVALS, select_sunday, poster_urls, official_page

MAPLESTATUS="https://maplestatus.info/api/games/maplestory/korea/worlds/servers"
NEXON="https://open.api.nexon.com/maplestory/v1"
class Sources:
    def __init__(self,session,key,store):
        self.session=session; self.key=key; self.store=store
        self.events_cache=None
        self.events_lock=asyncio.Lock()
    async def json(self,url,headers=None,params=None):
        async with self.session.get(url,headers=headers,params=params,allow_redirects=False) as r:
            if r.status!=200: raise RuntimeError(f"HTTP {r.status}")
            return await r.json(content_type=None)
    async def nexon(self,path):
        if not self.key: raise RuntimeError("NEXON_API_KEY 미설정")
        return await self.json(f"{NEXON}/{path}",{"x-nxopen-api-key":self.key})
    async def events(self):
        async with self.events_lock:
            now=datetime.now(KST)
            if self.events_cache and (now-self.events_cache[0]).total_seconds()<INTERVALS["event"]:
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
                async with self.session.get(f"{NEXON}/notice-event/detail",
                  headers={"x-nxopen-api-key":self.key},params={"notice_id":row["notice_id"]},allow_redirects=False) as r:
                    if r.status==200:
                        detail=await r.json(content_type=None)
                        images=poster_urls(detail.get("contents",""))
                        if images: return images
            except (aiohttp.ClientError,ValueError,TimeoutError,AttributeError): pass
        url=row.get("url")
        if not official_page(url): return []
        async with self.session.get(url,allow_redirects=False) as r:
            if r.status!=200: raise RuntimeError(f"포스터 페이지 HTTP {r.status}")
            return poster_urls(await r.text(),article_only=True)
    async def fetch(self,kind):
        if kind=="server": return await self.json(MAPLESTATUS)
        if kind=="maintenance": return self.rows(await self.nexon("notice"),"notice")
        if kind=="update": return self.rows(await self.nexon("notice-update"),"update_notice")
        rows=await self.events()
        if kind=="event": return rows
        if kind!="sunday": raise ValueError(kind)
        now=datetime.now(KST)
        row=select_sunday(rows,now)
        old=self.store.get_snapshot("sunday")
        if row is None and old: return old[0]
        if row is None: return {"event":None,"images":[]}
        try:
            images=await self.posters(row)
        except (aiohttp.ClientError,RuntimeError,ValueError,TimeoutError):
            images=[]
        if not images and old and (old[0].get("event") or {}).get("notice_id")==row.get("notice_id"):
            images=old[0].get("images",[])
        return {"event":row,"images":images}
