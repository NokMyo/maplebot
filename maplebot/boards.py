"""Discord embeds for the approved compact dashboard designs."""
import re
from datetime import timedelta
from urllib.parse import urlsplit
import discord
from .core import (TITLES, summarize_worlds, active_events, event_status, parse_time,
                   official_page, maintenance_rows, patch_groups, KST)

COLORS={"server":0x63C9A0,"sunday":0xE8B66A,"maintenance":0xDF916B,"update":0x86A9E8,"event":0xB6A4E8}
OLD_PATCH=0x62666F
DAYS=("월","화","수","목","금","토","일")

def stamp(dt,style="f"):
    return f"<t:{int(dt.timestamp())}:{style}>" if dt else "미확인"

def date_label(dt,full=False):
    if not dt: return "미확인"
    return f"{dt.strftime('%Y.%m.%d' if full else '%m.%d')} ({DAYS[dt.weekday()]})"

def korean_date(dt,weekday=False):
    if not dt: return "미확인"
    return f"{dt.month}월 {dt.day}일"+(f" {DAYS[dt.weekday()]}요일" if weekday else "")

def safe_text(text,limit=150):
    return discord.utils.escape_markdown(" ".join(str(text).split()))[:limit]

def safe_title(row):
    return safe_text(row.get("title","제목 없음"))

def linked(row,label=None):
    title=safe_text(label) if label else safe_title(row)
    url=row.get("url")
    return f"[{title}]({url})" if official_page(url) else title

def notice_link(row,label,section):
    result=linked(row,label)
    if len(result)<=800: return result
    return f"[{label}](https://maplestory.nexon.com/News/{section}) · 공지 목록"

def bounded(lines,empty,limit=3600,separator="\n",overflow="건 (공식 홈페이지 참조)"):
    if not lines: return empty
    result=[]
    for line in lines:
        if len(separator.join(result+[line]))>limit-55: break
        result.append(line)
    if len(result)<len(lines): result.append(f"… 외 {len(lines)-len(result)}{overflow}")
    return separator.join(result)

def base_embed(kind,updated,failed):
    e=discord.Embed(title=TITLES[kind],color=COLORS[kind])
    if failed:
        e.set_footer(text="갱신 실패 · 마지막 정상 수집" if updated else "갱신 실패 · 수집 데이터 없음")
        e.timestamp=updated
    return e

def render_server(e,payload,now):
    worlds=summarize_worlds(payload,now)
    e.title="메이플스토리 서버 상태"
    e.url="https://maplestatus.info/ko/maplestory/korea"
    # Inline columns are rendered by Discord; use full-width fields above and below.
    login_value="⚪ 미확인"
    columns=[[],[]]
    world_count=0
    for w in worlds:
        login=w["id"]=="login"
        counts=w["login_counts"] if login else w["channel_counts"]
        latency=w["login_latency"] if login else w["channel_latency"]
        total=sum(counts.values())
        if counts["down"]: icon,label="🔴","장애"
        elif counts["slow"]: icon,label="🟡","지연"
        elif not total or counts["unknown"]: icon,label="⚪","미확인"; latency=None
        else: icon,label="🟢","정상"
        measurement=f"`{latency} ms`" if latency is not None else ""
        if login:
            login_value=f"{icon} {label}"+(f" · {measurement}" if measurement else "")
        else:
            name=safe_text(w["name"],60)
            value=f"{icon} {measurement or label}"
            columns[world_count%2].append(f"**{name}**\n{value}")
            world_count+=1
    e.add_field(name="로그인 서버",value=login_value,inline=False)
    for column in columns:
        if column:
            e.add_field(name="\u200b",value=bounded(column,"",1024,separator="\n\n",
                        overflow="개 월드 (제목 링크 참조)"),inline=True)
    if not world_count:
        e.add_field(name="월드",value="조회 가능한 월드가 없습니다.",inline=False)
    e.add_field(name="\u200b",value="🟢 정상　🟡 지연　🔴 장애　⚪ 미확인\n수집된 채널 기준 · 5분 초과 데이터 미확인",inline=False)
    return [e]

def sunday_age(start,now):
    """Calendar weeks start Monday in KST; 5–8 weeks = about one month, etc."""
    if not start: return "개최일 미확인"
    start_day=start.astimezone(KST).date()
    today=now.astimezone(KST).date()
    weeks=((today-timedelta(days=today.weekday()))-
           (start_day-timedelta(days=start_day.weekday()))).days//7
    if weeks<=0: return "최신"
    if weeks<=4: return f"{weeks}주 전"
    return f"{(weeks-1)//4}달 전"

def sunday_url_parts(url):
    if not isinstance(url,str) or any(c.isspace() or ord(c)<32 or c=="\\" for c in url):
        return None
    try:
        p=urlsplit(url)
        if p.scheme=="https" and p.username is None and p.password is None and p.port in (None,443):
            return p
    except ValueError:
        pass
    return None

def sunday_notice_url(url):
    p=sunday_url_parts(url)
    if p and len(url)<=512 and official_page(url) and re.fullmatch(r"/News/Event/(?:Ongoing/|Closed/)?\d+/?",p.path,re.I):
        return url
    return None

def sunday_poster_url(url):
    p=sunday_url_parts(url)
    if p and len(url)<=2048 and p.hostname in {"lwi.nexon.com","ssl.nexon.com","maplestory.nexon.com","m.maplestory.nexon.com"} and re.search(r"\.(png|jpg|jpeg|gif|webp)$",p.path,re.I):
        return url
    return None

def render_sunday(e,payload,now):
    row=payload.get("event")
    if not row:
        e.description="다음 썬데이 메이플 공지 공개 대기 중"
        return [e]
    start,end=map(parse_time,(row.get("date_event_start"),row.get("date_event_end")))
    age=sunday_age(start,now)
    if age!="최신": e.colour=OLD_PATCH
    e.url=sunday_notice_url(row.get("url"))
    schedule=f"**{korean_date(start,True)}**"
    if start and end and end>=start:
        end_time=f"{end:%H:%M}" if start.date()==end.date() else f"{korean_date(end,True)} {end:%H:%M}"
        schedule+=f"\n{start:%H:%M} — {end_time}"
    else:
        schedule+="\n일정 미확인"
    e.description=f"**◆ {age}**\n\n{schedule}"
    label="공식 이벤트 페이지" if e.url else "공식 이벤트 목록"
    e.add_field(name=label,value=f"[{label}]({e.url or 'https://maplestory.nexon.com/News/Event/Ongoing'})",inline=False)
    images=list(dict.fromkeys(url for url in (payload.get("images") or []) if sunday_poster_url(url)))
    if not images:
        e.description+="\n포스터 미확인 · 공식 원문 참고"
        return [e]
    # Show just the first valid poster, using the untouched original CDN URL.
    e.set_image(url=images[0])
    return [e]

def render_events(e,payload,now):
    e.title="메이플스토리 이벤트"
    groups={"곧 종료":[],"진행 중":[],"진행 예정":[]}
    for row in active_events(payload,now):
        start,end=map(parse_time,(row.get("date_event_start"),row.get("date_event_end")))
        if now<start:
            group="진행 예정"
            date=f"{korean_date(start)} ~ {korean_date(end)}"
        else:
            group="곧 종료" if end-now<=timedelta(days=14) else "진행 중"
            date=f"{korean_date(end)} 종료"
        groups[group].append(f"**{linked(row)}**\n{date}")
    sections=[]
    nonempty=sum(bool(rows) for rows in groups.values())
    budget=3650//max(nonempty,1)
    for name,rows in groups.items():
        if rows:
            sections.append(f"**{name}**\n\n"+bounded(rows,"",budget-65,separator="\n\n"))
    e.description="\n\n".join(sections) or "진행 중이거나 예정된 이벤트가 조회되지 않았습니다."
    return [e]

def maintenance_notice_url(row):
    """Accept only an official notice article URL suitable for a Discord link button."""
    url=row.get("url")
    if not isinstance(url,str) or len(url)>512 or any(c.isspace() or ord(c)<32 or c=="\\" for c in url):
        return None
    try:
        p=urlsplit(url)
        if (official_page(url) and p.port in (None,443) and
            re.fullmatch(r"/News/Notice(?:/[A-Za-z]+)?/\d+/?",p.path,re.I)):
            return url
    except ValueError:
        pass
    return None

def render_maintenance(e,payload,now):
    e.title="서버 점검"
    rows=maintenance_rows(payload,now)
    if not rows:
        e.description="최근 점검 공지가 조회되지 않았습니다.\n실제 서버 상태는 서버 상태판을 확인하세요."
        return [e]
    # Prefer active/upcoming notices, except where a newer terminal notice
    # explicitly matches the same schedule. Never match on an inferred date.
    rank={"공지 기준 점검 시간":0,"점검 예정":1}
    terminal_dates={}
    for row,status,start,end in rows:
        posted=parse_time(row.get("date"))
        if status in {"완료 공지","취소 공지"} and start and end and posted:
            key=(start,end)
            terminal_dates[key]=max(posted,terminal_dates.get(key,posted))
    rows=[item for item in rows if not (
        item[1] in rank and (item[2],item[3]) in terminal_dates and
        (posted:=parse_time(item[0].get("date"))) and
        posted<=terminal_dates[(item[2],item[3])])]
    rows.sort(key=lambda item:(rank.get(item[1],2),
                                (item[2]-now).total_seconds() if item[1]=="점검 예정" and item[2] else
                                -(parse_time(item[0].get("date")) or now).timestamp()))
    row,status,start,end=rows[0]
    status_colors={"점검 예정":0xEBC36E,"공지 기준 점검 시간":0xE5A568,"완료 공지":0x64CA9A}
    if status in status_colors: e.colour=status_colors[status]
    e.url=maintenance_notice_url(row)
    icon="✅" if status=="완료 공지" else "🟠" if status=="공지 기준 점검 시간" else "🟡" if status=="점검 예정" else "⚪"
    label={"완료 공지":"점검 완료","공지 기준 점검 시간":"점검 진행 중 (공지 기준)"}.get(status,status)
    e.description=f"**{icon} {label}**\n{safe_title(row)}"
    if start and end:
        e.description+="\n\n"+korean_date(start,True)
        e.add_field(name="시작 시간",value=f"{start:%H:%M}",inline=True)
        end_value=f"{end:%H:%M}" if start.date()==end.date() else f"{date_label(end)} {end:%H:%M}"
        e.add_field(name="예정 종료",value=end_value,inline=True)
        if status=="공지 기준 점검 시간" and end>start:
            percent=min(99,int(100*max(0,min(1,(now-start)/(end-start)))))
            filled=percent//5
            bar="█"*filled+"░"*(20-filled)
            e.add_field(name="예정 시간 기준 진행률",value=f"{percent}%\n{bar}\n{stamp(end,'R')} 예정 종료",inline=False)
        elif status=="점검 예정":
            e.add_field(name="점검 시작",value=stamp(start,"R"),inline=False)
    if status=="완료 공지":
        e.add_field(name="점검 완료",value="100%\n"+"█"*20+"\n공식 점검 완료 공지 확인됨",inline=False)
    if e.url:
        e.add_field(name="공식 공지",value=linked(row,"점검 공지 확인"),inline=False)
    else:
        e.add_field(name="공식 공지",value="[공식 공지 목록 보기](https://maplestory.nexon.com/News/Notice)",inline=False)
    relevant=[x for x in rows[1:] if x[1] in rank]
    if relevant:
        other=[f"{linked(x[0]) if maintenance_notice_url(x[0]) else safe_title(x[0])} · {x[1]}" for x in relevant[:4]]
        e.add_field(name="추가 점검 공지",value=bounded(other,"",950),inline=False)
    return [e]

def patch_links(rows,limit):
    links=[]
    fallback=False
    for i,row in enumerate(rows,1):
        match=re.search(r"\(([^()]*)\)\s*$",str(row.get("title","")))
        label=("전체 패치노트 보기" if len(rows)==1 else
               match.group(1)[:50] if match else f"패치노트 {i}")
        link=linked(row,label)
        if len(link)>300 or not official_page(row.get("url")):
            # Do not truncate a Markdown URL or silently drop notice details.
            link=f"{safe_text(label)} (공지 목록 참고)"
            fallback=True
        links.append(link)
    joined=" · ".join(links)
    if len(joined)>limit:
        fallback=True
    if not fallback:
        return joined
    listing="[공식 업데이트 목록](https://maplestory.nexon.com/News/Update)"
    return bounded(links,"",limit-len(listing)-1,separator=" · ",
                   overflow="개 공지 (목록 참조)")+"\n"+listing

def render_updates(e,payload):
    groups=patch_groups(payload)
    if not groups:
        e.title="업데이트"
        e.description=bounded([linked(row) for row in payload[:12]],"현재 조회된 패치 소식이 없습니다.")
        return [e]
    result=[]
    for i,(version,rows) in enumerate(groups):
        card=e if i==0 else discord.Embed(color=OLD_PATCH)
        card.title=f"{version} · 최신" if i==0 else version
        dates=[d for r in rows if (d:=parse_time(r.get("date")))]
        date=max(dates).strftime("%Y.%m.%d") if dates else "게시일 미확인"
        # Keep multiple split announcements in one version and take headings fairly across them.
        all_headings=[]
        for depth in range(40):
            for row in rows:
                headings=row.get("headings") or []
                if depth<len(headings) and isinstance(headings[depth],str) and headings[depth] not in all_headings:
                    all_headings.append(headings[depth])
        count=12 if i==0 else 6
        bullets=["• "+safe_text(x,100) for x in all_headings[:count]]
        summary=bounded(bullets,"수정 내역 미확인 · 공식 원문 참고",680 if i==0 else 470)
        if len(all_headings)>count:
            summary+=f"\n… 외 {len(all_headings)-count}개 항목은 원문 참고"
        if any(not row.get("headings") for row in rows) and all_headings:
            summary+="\n일부 공지의 소제목 미확인"
        if any(row.get("headings_stale") for row in rows):
            summary+="\n일부 상세 정보 갱신 실패 · 이전 소제목 표시"
        prefix=f"{date}\n\n**주요 수정 내역**\n{summary}\n\n"
        if len(rows)>1:
            prefix+="**전체 패치노트 보기**\n"
        # Limit each of the three cards while retaining detail/refresh warnings.
        card.description=prefix+patch_links(rows,1220-len(prefix))
        result.append(card)
    return list(reversed(result))

def render(kind,payload,updated,now,failed=False):
    e=base_embed(kind,updated,failed)
    if payload is None:
        e.description="아직 수집된 정보가 없습니다. API 연결 및 설정을 확인해 주세요."
        return [e]
    if kind=="server": return render_server(e,payload,now)
    if kind=="sunday": return render_sunday(e,payload,now)
    if kind=="event": return render_events(e,payload,now)
    if kind=="update": return render_updates(e,payload)
    if kind=="maintenance": return render_maintenance(e,payload,now)
    raise ValueError(kind)
