"""Pure normalization and durable board configuration."""
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from statistics import median
from urllib.parse import urljoin, urlsplit

KST = timezone(timedelta(hours=9))
TITLES = {"server":"서버 상태", "sunday":"썬데이 메이플", "maintenance":"점검 상태",
          "update":"업데이트", "event":"이벤트"}
INTERVALS = {"server":60,"sunday":600,"maintenance":300,"update":172800,"event":86400}

def parse_time(value):
    if not isinstance(value, str): return None
    try:
        dt = datetime.fromisoformat(value.replace("Z","+00:00"))
        return dt.replace(tzinfo=KST) if dt.tzinfo is None else dt.astimezone(KST)
    except ValueError:
        return None

def summarize_worlds(payload, now):
    if not isinstance(payload,list) or not payload:
        raise ValueError("서버 목록 응답이 비어 있거나 올바르지 않습니다")
    worlds=[]
    for world in payload:
        info=world["info"]; data=world["data"]
        if not isinstance(data,list): raise ValueError("서버 목록 형식 오류")
        name=info.get("localized",{}).get("ko") or info.get("name") or info["_id"]
        row=dict(name=name, id=info.get("_id",""), channels=0, other=0,
                 normal=0, down=0, slow=0, unknown=0, latency=None)
        pings=[]
        channel_counts=dict(normal=0,down=0,slow=0,unknown=0)
        channel_pings=[]
        login_counts=dict(normal=0,down=0,slow=0,unknown=0)
        login_pings=[]
        for s in data:
            label=str(s.get("name",""))+" "+str(s.get("_id",""))
            is_channel=bool(re.search(r"channel|채널|^ch[-_ ]?\d",label,re.I))
            row["channels" if is_channel else "other"]+=1
            is_login=bool(re.search(r"login|로그인",label,re.I))
            value=None
            stamp=parse_time(s.get("last_updated"))
            signal=s.get("status")
            latency=(s.get("latency") or {}).get("now") or {}
            rating=latency.get("rating")
            if stamp is None or abs((now-stamp).total_seconds())>300:
                state="unknown"
            elif signal is False or (type(signal) is int and signal==0): state="down"
            elif signal is True or (type(signal) is int and signal==1):
                state="normal" if rating=="normal" else "slow" if rating in {"slow","lag","high","warning","delayed","poor"} else "unknown"
                value=latency.get("value")
                if type(value) in (int,float) and 0<=value<100000:
                    pings.append(value)
                    if is_channel: channel_pings.append(value)
                    if is_login: login_pings.append(value)
            else: state="unknown"
            row[state]+=1
            if is_channel: channel_counts[state]+=1
            if is_login: login_counts[state]+=1
        row["channel_counts"]=channel_counts
        row["channel_latency"]=round(median(channel_pings)) if channel_pings else None
        row["login_counts"]=login_counts
        row["login_latency"]=round(median(login_pings)) if login_pings else None
        row["latency"]=round(median(pings)) if pings else None
        worlds.append(row)
    return worlds

def is_sunday(row):
    return "썬데이메이플" in re.sub(r"\s+","",str(row.get("title",""))) or "선데이메이플" in re.sub(r"\s+","",str(row.get("title","")))

def event_status(row, now):
    start,end=map(parse_time,(row.get("date_event_start"),row.get("date_event_end")))
    if not start or not end or end<start: return "일정 미확인"
    if now<start: return "진행 예정"
    return "진행 중" if now<=end else "종료"

def this_week(start,now):
    return start is not None and start.astimezone(KST).isocalendar()[:2]==now.astimezone(KST).isocalendar()[:2]

def select_sunday(rows, now):
    candidates=[x for x in rows if is_sunday(x) and this_week(parse_time(x.get("date_event_start")),now)]
    upcoming=[x for x in candidates if event_status(x,now) in {"진행 중","진행 예정"}]
    if upcoming:
        return min(upcoming,key=lambda x: (event_status(x,now)!="진행 중",parse_time(x["date_event_start"])))
    return max(candidates,key=lambda x: parse_time(x.get("date_event_end")) or parse_time(x.get("date")) or datetime.min.replace(tzinfo=KST),default=None)

def active_events(rows, now):
    return sorted([r for r in rows if not is_sunday(r) and event_status(r,now) in {"진행 중","진행 예정"}],
                  key=lambda r:parse_time(r["date_event_end"]))

def official_page(url):
    p=urlsplit(url or "")
    return p.scheme=="https" and p.hostname in {"maplestory.nexon.com","m.maplestory.nexon.com"} and not p.username and not p.password

class SundayPage(HTMLParser):
    """Extract official event title links and the explicitly stated article period."""
    def __init__(self):
        super().__init__()
        self.links=[]; self.href=None; self.link_text=[]
        self.period=[]; self.in_period=False
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="a":
            self.href=a.get("href"); self.link_text=[]
        if tag=="span" and "event_date" in (a.get("class") or "").split():
            self.in_period=True
    def handle_data(self,data):
        if self.href: self.link_text.append(data)
        if self.in_period: self.period.append(data)
    def handle_endtag(self,tag):
        if tag=="a" and self.href:
            title=" ".join("".join(self.link_text).split())
            url=urljoin("https://maplestory.nexon.com/",self.href)
            if is_sunday({"title":title}) and official_page(url):
                self.links.append((title,url))
            self.href=None
        if tag=="span" and self.in_period: self.in_period=False

def sunday_links(html,section):
    page=SundayPage(); page.feed(html); page.close()
    links=[]
    for title,url in page.links:
        match=re.fullmatch(r"/News/Event/"+re.escape(section)+r"/(\d+)",urlsplit(url).path,re.I)
        if match and (title,url) not in links: links.append((title,url))
    return links

def sunday_article(html,title,url):
    page=SundayPage(); page.feed(html); page.close()
    dates=re.findall(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일\s*(\d{1,2})시\s*(\d{1,2})분"," ".join(page.period))
    if len(dates)!=2: raise ValueError("썬데이 메이플 기간 미확인")
    start,end=(datetime(*map(int,d),tzinfo=KST) for d in dates)
    if end<start: raise ValueError("썬데이 메이플 기간 오류")
    return {"title":title,"url":url,"notice_id":int(urlsplit(url).path.rsplit("/",1)[-1]),
            "date_event_start":start.isoformat(),"date_event_end":end.isoformat()}

class Posters(HTMLParser):
    def __init__(self, article_only):
        super().__init__()
        self.article_only=article_only; self.depth=0; self.urls=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="div":
            if self.depth: self.depth+=1
            elif "new_board_con" in a.get("class","").split(): self.depth=1
        if tag!="img" or (self.article_only and not self.depth): return
        src=a.get("data-src") or a.get("src") or ""
        url=urljoin("https://maplestory.nexon.com/",src)
        p=urlsplit(url)
        if p.scheme!="https" or p.hostname not in {"lwi.nexon.com","ssl.nexon.com","maplestory.nexon.com","m.maplestory.nexon.com"}: return
        if not re.search(r"\.(png|jpg|jpeg|gif|webp)$",p.path,re.I): return
        if "/renewal/common/" in p.path or url in self.urls: return
        self.urls.append(url)
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag=="div": self.handle_endtag(tag)
    def handle_endtag(self,tag):
        if tag=="div" and self.depth: self.depth-=1

def poster_urls(html,article_only=False):
    parser=Posters(article_only)
    parser.feed(html or "")
    return parser.urls

# Only interpret a date/time explicitly present in a title; do not speculate
# about actual availability or infer completion from the scheduled end.
def maintenance_window(row,now):
    title=str(row.get("title","")).replace("：",":")
    date=re.search(r"(?<!\d)(\d{1,2})[/.](\d{1,2})(?!\d)",title)
    hours=re.search(r"(\d{1,2}):(\d{2})\s*[~～–-]\s*(\d{1,2}):(\d{2})",title)
    if hours and "연장" in title:
        changes=re.findall(r"(?:→|->|⇒)\s*(\d{1,2}):(\d{2})",title[hours.end():])
        if changes:
            title=title[:hours.start(3)]+":".join(changes[-1])
            hours=hours.re.search(title)
    if not date or not hours: return None,None
    base=parse_time(row.get("date")) or now
    m,d=map(int,date.groups()); h1,m1,h2,m2=map(int,hours.groups())
    try:
        day=min((datetime(y,m,d,tzinfo=KST) for y in range(base.year-1,base.year+2)),key=lambda dt:abs(dt-base))
        if h1>24 or h2>24 or m1>59 or m2>59 or (h1==24 and m1) or (h2==24 and m2): return None,None
        start=day+timedelta(hours=h1,minutes=m1); end=day+timedelta(hours=h2,minutes=m2)
        if end<start: end+=timedelta(days=1)
        return start,end
    except ValueError: return None,None

def remember_extensions(rows,previous,now):
    """Compare only the same notice and start, keeping the last distinct end."""
    def key(row):
        return row.get("notice_id") or row.get("url")
    old={key(r):r for r in previous if key(r)}
    for row in rows:
        prior=old.get(key(row))
        if not prior: continue
        start,end=maintenance_window(row,now)
        earlier,stop=maintenance_window(prior,now)
        if not start or earlier!=start: continue
        if stop<end:
            row["_previous_end"]=stop.isoformat()
        elif stop==end and prior.get("_previous_end"):
            row["_previous_end"]=prior["_previous_end"]

def maintenance_rows(rows,now):
    result=[]
    for row in rows:
        title=str(row.get("title",""))
        if not ("점검" in title or "클라이언트 패치" in title): continue
        start,end=maintenance_window(row,now)
        if "취소" in title: status="취소 공지"
        elif re.search(r"완료|종료",title) and not re.search(r"(?:완료|종료)\s*(?:예정|시간)",title): status="완료 공지"
        elif start is None: status="시간 미확인 · 원문 확인"
        elif now<start: status="점검 예정"
        elif now<end: status="공지 기준 점검 시간"
        else: status="예정 시간 경과 · 완료 미확인"
        result.append((row,status,start,end))
    return result

class Store:
    def __init__(self,path):
        self.db=sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS boards(guild INTEGER, kind TEXT, channel INTEGER, message INTEGER, PRIMARY KEY(guild,kind))")
        self.db.execute("CREATE TABLE IF NOT EXISTS snapshots(kind TEXT PRIMARY KEY, payload TEXT, updated TEXT)")
        self.db.commit()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
    def close(self): self.db.close()
    def boards(self):
        return self.db.execute("SELECT guild,kind,channel,message FROM boards ORDER BY guild,kind").fetchall()
    def put_board(self,guild,kind,channel,message):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO boards VALUES(?,?,?,?)",(guild,kind,channel,message))
    def remove_board(self,guild,kind):
        with self.db: self.db.execute("DELETE FROM boards WHERE guild=? AND kind=?",(guild,kind))
    def put_snapshot(self,kind,payload,now):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO snapshots VALUES(?,?,?)",(kind,json.dumps(payload,ensure_ascii=False),now.isoformat()))
    def get_snapshot(self,kind):
        row=self.db.execute("SELECT payload,updated FROM snapshots WHERE kind=?",(kind,)).fetchone()
        return (json.loads(row[0]),parse_time(row[1])) if row else None

class PatchHeadings(HTMLParser):
    """Collect only explicit article TOC anchors or semantic headings."""
    def __init__(self,article_only):
        super().__init__()
        self.article_only=article_only
        self.depth=0
        self.capture=None
        self.parts=[]
        self.toc=[]
        self.headings=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="div":
            if self.depth: self.depth+=1
            elif "new_board_con" in (a.get("class") or "").split(): self.depth=1
        if self.article_only and not self.depth: return
        if self.capture: return
        if tag=="a" and (a.get("href") or a.get("data-href") or "").startswith("#toc_"):
            self.capture=(tag,self.toc); self.parts=[]
        elif tag in {"h1","h2","h3","h4"}:
            self.capture=(tag,self.headings); self.parts=[]
    def handle_data(self,data):
        if self.capture: self.parts.append(data)
    def handle_endtag(self,tag):
        if self.capture and self.capture[0]==tag:
            text=" ".join("".join(self.parts).split()).strip("■▪ ")
            if text and len(text)<=150 and text not in {"목차","업데이트","업데이트 목록"} and text not in self.capture[1]:
                self.capture[1].append(text)
            self.capture=None
        if tag=="div" and self.depth: self.depth-=1
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        self.handle_endtag(tag)

def patch_headings(html, article_only=False):
    if not isinstance(html,str): return []
    parser=PatchHeadings(article_only)
    parser.feed(html)
    parser.close()
    return (parser.toc or parser.headings)[:40]

def patch_version(row):
    # Limit the first component to avoid misidentifying YYYY.MM.DD as a version.
    match=re.search(r"(?<![\d.])(\d{1,2}\.\d{1,2}\.\d{1,4})(?![\d.])",str(row.get("title","")))
    return match.group(1) if match else None

def patch_groups(rows,limit=3):
    groups={}
    for row in rows:
        version=patch_version(row)
        if version:
            groups.setdefault(version,[]).append(row)
    versions=sorted(groups,key=lambda v:tuple(map(int,v.split("."))),reverse=True)[:limit]
    return [(v,sorted(groups[v],key=lambda r:("이벤트" in str(r.get("title","")),str(r.get("date","")),str(r.get("notice_id",""))))) for v in versions]
