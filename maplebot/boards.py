"""Discord embed construction from source snapshots."""
import discord
from .core import TITLES, summarize_worlds, active_events, event_status, parse_time, official_page, maintenance_rows

SOURCES={"server":"MapleStatus.info (비공식)","sunday":"넥슨 공식 이벤트","event":"넥슨 공식 이벤트",
         "update":"넥슨 공식 업데이트","maintenance":"넥슨 공식 공지"}
def stamp(dt,style="f"):
    return f"<t:{int(dt.timestamp())}:{style}>" if dt else "미확인"
def safe_title(row):
    return discord.utils.escape_markdown(str(row.get("title","제목 없음")))[:150].replace("\n"," ")
def linked(row):
    title=safe_title(row)
    url=row.get("url")
    return f"[{title}]({url})" if official_page(url) else title

def render(kind,payload,updated,now,failed=False):
    e=discord.Embed(title=TITLES[kind],color=0xd97706 if failed else 0x378463)
    if kind=="server":
        e.set_footer(text=SOURCES[kind])
    if failed:
        e.set_footer(text=("갱신 실패 · 마지막 정상 수집" if updated else "갱신 실패 · 수집 데이터 없음")
                          + (" · MapleStatus.info (비공식)" if kind=="server" else ""))
        e.timestamp=updated
    if payload is None:
        e.description="아직 수집된 정보가 없습니다. API 연결 및 설정을 확인해 주세요."
        e.color=0xd97706
        return [e]
    if kind=="server":
        worlds=summarize_worlds(payload,now)
        lines=[]
        for w in worlds:
            count=sum(w[k] for k in ("normal","slow","down","unknown"))
            status=("🔴" if w["down"] else "🟡" if w["slow"] or w["unknown"] or not count else "🟢")
            if not w["channels"] and w["id"]!="login":
                status="⚪"
            name=discord.utils.escape_markdown(str(w["name"]))[:60]
            line=f"{status} **{name}**  정상 {w['normal']} · 지연 {w['slow']} · 미응답 {w['down']} · 미확인 {w['unknown']}"
            if w["latency"] is not None: line+=f" · 중앙값 {w['latency']}ms"
            line+=f"\n　채널 {w['channels']}개 관측 / 기타 {w['other']}개"
            if w["channels"]==0: line+=" (채널 정보 미제공)"
            lines.append(line)
        e.description=("\n".join(lines)[:3650]+"\n\n※ 관측된 서버만 표시합니다. 목록 누락·캐시샵만 제공되는 월드는 전체 가동 여부를 알 수 없습니다. 응답 지연은 혼잡도가 아닙니다. 5분 초과 데이터는 미확인 처리합니다.")
        e.url="https://maplestatus.info/ko/maplestory/korea"
        if any(w["down"] for w in worlds): e.color=0xd05454
        elif any(w["unknown"] or w["slow"] or not w["channels"] for w in worlds): e.color=0xd97706
    elif kind=="sunday":
        row=payload.get("event")
        if not row:
            e.description="최신 썬데이 메이플 공지를 기다리는 중입니다."
        else:
            status=event_status(row,now)
            e.description=f"**{status}**\n{stamp(parse_time(row.get('date_event_start')))} ~ {stamp(parse_time(row.get('date_event_end')))}\n{linked(row)}"
            images=payload.get("images",[])
            if status=="종료": e.description+="\n다음 공지 공개 대기 중"
            if images:
                e.set_image(url=images[0])
                if len(images)>1: e.description+=f"\n추가 포스터 {len(images)-1}장 아래 표시"
            else: e.description+="\n포스터를 불러오지 못했습니다. 공식 원문을 확인해 주세요."
            return [e]+[discord.Embed(title=f"썬데이 메이플 · {i+2}",color=e.color).set_image(url=url)
                        for i,url in enumerate(images[1:8])]
    elif kind=="event":
        rows=active_events(payload,now)
        lines=[f"• {linked(row)} — {event_status(row,now)} · 종료 {stamp(parse_time(row.get('date_event_end')),'R')}" for row in rows]
        e.description=bounded(lines,"진행 중이거나 예정된 이벤트가 조회되지 않았습니다.")
    elif kind=="update":
        lines=[f"• {linked(row)} · {stamp(parse_time(row.get('date')),'d')}" for row in payload[:12]]
        e.description=bounded(lines,"현재 조회된 패치 소식이 없습니다.")
    else:
        rows=maintenance_rows(payload,now)
        lines=[]
        for row,status,start,end in rows[:8]:
            line=f"• {linked(row)}\n　**{status}**"
            if start and end: line+=f" · {stamp(start)} ~ {stamp(end)}"
            if end and status in {"점검 예정","공지 기준 점검 시간"}:
                line+=f" · 예정 종료 {stamp(end,'R')}"
            lines.append(line)
        e.description=bounded(lines,"최근 점검 공지가 조회되지 않았습니다.")+"\n\n실제 종료·가동 여부는 공식 완료 공지와 서버 상태를 참고하세요."
    return [e]

def bounded(lines,empty):
    if not lines: return empty
    result=[]
    for line in lines:
        if len("\n".join(result+[line]))>3600: break
        result.append(line)
    if len(result)<len(lines): result.append(f"… 외 {len(lines)-len(result)}건 (공식 홈페이지 참조)")
    return "\n".join(result)
