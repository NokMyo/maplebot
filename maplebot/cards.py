"""Local HTML cards. Only generated labels and parsed dates enter the renderer."""
import asyncio
import base64
import hashlib
import aiohttp
import io
import logging
import os
import shutil
import time
from functools import lru_cache
from pathlib import Path

import discord

from .core import parse_time, KST, this_week

log = logging.getLogger(__name__)
retry_at = 0
RED = "#ffb6a6 #aa3023 #df4937"
GREY = "#dedfe5 #505563 #858995"


def date(dt):
    return f"{dt.month}월 {dt.day}일 ({'월화수목금토일'[dt.weekday()]})"


def duration(delta):
    h, m = divmod(max(1, int((delta.total_seconds()+59)//60)), 60)
    return " ".join(filter(None, [f"{h}시간" if h else "", f"{m}분" if m else ""]))


def week_label(start,now):
    if this_week(start,now):
        return "이번주!"
    today=now.astimezone(KST).date()
    day=start.astimezone(KST).date()
    weeks=((today-day).days-today.weekday()+day.weekday())//7
    if weeks<0:
        return "다음주" if weeks==-1 else f"{-weeks}주후"
    return f"{weeks}주전"


def sunday(start,end,age):
    style="past" if age.endswith("전") else ""
    period = "일정 미확인"
    if end and end >= start:
        extra = date(end)+" " if start.date()!=end.date() else ""
        period = f"{start:%H:%M} – {extra}{end:%H:%M}"
    return f'<section class="date"><em class="{style}">{age}</em><strong>{date(start)}</strong><span>{period}</span></section>'


def line(left, right, middle=""):
    return f'<div class="line">{left}{middle}{right}</div>'


def status(colors, title, detail="", body=""):
    light, ink, fill = colors.split()
    style = f"--light:{light};--ink:{ink};--fill:{fill}"
    sheet = f'<div class="sheet">{body}</div>' if body else ""
    return (f'<div style="{style}"><section class="status"><strong>{title}</strong>'
            f'{detail}</section>{sheet}</div>')


def progress(percent):
    done = percent == 100
    label = "공식 완료 공지 확인" if done else "예정 시간 기준"
    return (f'<div class="track {"full" if done else ""}"><div style="width:{percent}%"></div></div>'
            +line(f"<span>{label}</span>", f"<span>{percent}%</span>"))


def maintenance(row, state, start, end, now):
    if not row:
        return status(GREY, "점검 공지 없음", "", "최근 점검 공지가 없어요.")
    title = row.get("title","")
    timing = ""
    if start and end:
        stop = f"{end:%H:%M}" if start.date()==end.date() else f"{end:%m.%d %H:%M}"
        timing = line(f"<b>{start:%H:%M}</b>", f"<b>{stop}</b>", f"<span>{date(start)}</span>")
    if state == "취소 공지":
        cancelled = line(date(start), f"<del>{start:%H:%M} – {stop}</del>") if timing else ""
        return status(GREY, "점검 취소", "공식 취소 공지 확인", cancelled)
    if state == "완료 공지":
        # A scheduled end is not proof of the actual completion time.
        return status("#98e6af #15744e #38b481", "점검 완료", date(start) if start else "", progress(100))
    if not timing:
        return ""
    if now >= end:
        return status("#ddd1ff #64419f #906bc8", "종료 확인 중", "공식 완료 공지 대기",
                      timing+'<div class="note">아직 완료 공지 안뜸 ㅋ</div>')
    upcoming = now < start
    remaining = duration((start if upcoming else end)-now)+(" 후 시작" if upcoming else " 후 종료 예정")
    bar = "" if upcoming else progress(min(99, int(100*(now-start)/(end-start))))
    previous = parse_time(row.get("_previous_end"))
    if previous and previous < end:
        old = f"{previous:%H:%M}" if previous.date()==start.date() else f"{previous:%m.%d %H:%M}"
        change = line("<span>종료 예정 시각</span>",
                      f'<div class="change"><del>{old}</del><i></i><b>{stop}</b></div>')
        note = f'<div class="note">{date(start)} {start:%H:%M} 시작 · {remaining}</div>'
        return status(RED, "점검 연장", duration(end-previous)+" 연장", change+bar+note)
    if "연장" in title or "긴급" in title:
        return status(RED, "점검 연장" if "연장" in title else "긴급 점검", remaining, timing+bar)
    if upcoming:
        return status("#ffda86 #945400 #dfa000", "점검 예정", remaining,
                      timing+line("<span>시작 예정</span>", "<span>종료 예정</span>"))
    return status("#ffc198 #a13e0b #ef802b", "점검 진행 중", remaining, timing+bar)


# Keep just one source image in memory. No API headers, cookies or redirects.
_last_poster = None

async def poster(url):
    global _last_poster
    from .boards import sunday_poster_url
    if not sunday_poster_url(url):
        raise ValueError("invalid poster")
    if _last_poster and _last_poster[0]==url and time.monotonic()<_last_poster[1]:
        return _last_poster[2]
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
        async with session.get(url,allow_redirects=False) as response:
            if response.status!=200:
                raise ValueError("poster unavailable")
            data=bytearray()
            async for piece in response.content.iter_chunked(65536):
                data.extend(piece)
                if len(data)>16*1024*1024:
                    raise ValueError("poster too large")
    mime=next((fmt for magic,fmt in [(b"\x89PNG","png"),(b"\xff\xd8","jpeg"),(b"GIF8","gif"),(b"RIFF","webp")]
               if data.startswith(magic)),None)
    if not mime:
        raise ValueError("invalid poster format")
    src="data:image/"+mime+";base64,"+base64.b64encode(data).decode("ascii")
    _last_poster=(url,time.monotonic()+600,src)
    return src


@lru_cache(maxsize=3)
def png(kind, body):
    from playwright.sync_api import sync_playwright
    source = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    source = source.replace("{{title}}", "서버 점검" if kind=="maintenance" else "썬데이 메이플")
    with sync_playwright() as api:
        browser = api.chromium.launch(executable_path=os.getenv("MAPLEBOT_CHROMIUM") or
                                      shutil.which("chromium") or shutil.which("google-chrome"), timeout=10000)
        try:
            page = browser.new_page(viewport={"width":640,"height":700}, offline=True, device_scale_factor=2)
            page.set_default_timeout(6000)
            page.set_content(source.replace("{{body}}",body))
            page.evaluate("Promise.all([document.fonts.ready,...Array.from(document.images,i=>i.decode())])")
            article=page.locator("article")
            if article.bounding_box()["height"]>8000:
                raise ValueError("poster too tall")
            result=article.screenshot()
            if kind=="sunday" and len(result)>9*1024*1024:
                result=article.screenshot(type="jpeg",quality=90)
            return result
        finally:
            browser.close()


async def publish(kind, target, edit, embed, native, mentions):
    global retry_at
    method = target.edit if edit else target.send
    old = getattr(target,"attachments",[]) if edit else []
    body = getattr(embed,"card_html",None)
    weekly=kind=="sunday"
    previous=next((a for a in old if a.filename.startswith("sunday-")),None)
    if weekly and previous and not embed.image.url:
        return target
    if body and (weekly or (not embed.footer.text and time.monotonic() >= retry_at)):
        try:
            name=kind
            if weekly and embed.image.url:
                key=repr((body,embed.image.url,embed.url)).encode()
                name="sunday-"+hashlib.sha256(key).hexdigest()[:20]
                if previous and previous.filename.rsplit(".",1)[0]==name:
                    return target
                src=await poster(embed.image.url)
                body+=f'<img class="poster" src="{src}">'
            data = await asyncio.wait_for(asyncio.to_thread(png,kind,body),22)
            name += ".jpg" if data.startswith(b"\xff\xd8") else ".png"
            alt = None if weekly else " ".join((embed.description or "").split())[:950]
            file = discord.File(io.BytesIO(data),filename=name,description=alt)
            ui = discord.ui
            view = ui.LayoutView(timeout=None)
            view.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://"+name,description=alt)))
            for field in embed.fields:
                if field.name == "추가 점검 공지":
                    view.add_item(ui.TextDisplay("**추가 점검 공지**\n"+field.value))
            for container in native.children:
                for child in list(container.children):
                    if isinstance(child,ui.ActionRow):
                        view.add_item(ui.ActionRow(*(ui.Button(label=b.label,url=b.url) for b in child.children)))
            try:
                return await method(view=view,allowed_mentions=mentions,
                                    **({"attachments":[file]} if edit else {"file":file}))
            except discord.HTTPException as exc:
                if exc.status not in (400,403,413):
                    raise
                log.warning("Card upload rejected (%s)",exc.status)
        except discord.HTTPException:
            raise
        except Exception as exc:
            if not weekly: retry_at = time.monotonic()+300
            log.warning("Dashboard image unavailable (%s)",type(exc).__name__)
    if weekly and previous:
        raise RuntimeError("preserving previous Sunday card")
    return await method(view=native,allowed_mentions=mentions,**({"attachments":[]} if old else {}))
