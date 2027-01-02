"""Local HTML-to-image summaries. Keep interactive content in Discord."""
import asyncio
import base64
import hashlib
import html
import io
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from functools import lru_cache

import discord

log=logging.getLogger(__name__)
ROOT=Path(__file__).parent
ENABLED=False
retry_after=0.0
LABELS={"server":"LOGIN","event":"EVENTS","update":"PATCH NOTES",
        "sunday":"SUNDAY","maintenance":"SERVICE","now":"BROADCAST"}
COLORS={"server":"72e6bb","event":"cdb2ff","update":"91bfff","sunday":"ffcf70",
        "maintenance":"ffad80","now":"ff94a9"}


def configure():
    global ENABLED
    ENABLED=os.getenv("MAPLEBOT_HTML","1")!="0"


def summary(kind,view):
    groups=[[x.content for x in box.children if isinstance(x,discord.ui.TextDisplay)]
            for box in view.children]
    lines=groups[0]
    def clean(value):
        value=re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',value)
        return re.sub(r'[*#`◆🟢🟡🔴⚪●🟠✅]','',value).strip()
    title=clean(lines[0])
    detail=clean(lines[1].splitlines()[0]) if len(lines)>1 else ""
    color=COLORS[kind]
    if kind=="server":
        detail=clean(lines[1].splitlines()[-1]) if len(lines)>1 else "미확인"
        title="로그인 서버"
        for status,tint in (("장애","ff808c"),("지연","ffd470"),("미확인","b8c2d2")):
            if status in detail: color=tint
    elif kind=="event":
        names=[clean(line.splitlines()[0]) for line in lines[1:]
               if line.startswith(("**곧 종료**","**진행 중**","**진행 예정**"))]
        detail="  ·  ".join(names) or "이벤트 안내"
    elif kind=="update":
        title="메이플스토리 업데이트"
        detail=clean(groups[-1][0]) if "최신" in groups[-1][0] else "패치 안내"
    elif kind=="now":
        title="Maple NOW" if "최신" not in title else "Maple NOW · 최신"
    if any("갱신 실패" in x for g in groups for x in g):
        detail="갱신 실패 · 마지막 확인 정보"
        color="ffad80"
    return title,detail[:60] or "정보 확인 중",color


def document(kind,values):
    title,detail,color=values
    page=(ROOT/"card.html").read_text(encoding="utf8")
    page=page.replace('id="card"',f'id="card" style="--accent:#{color};--tint:#{color}33"')
    fields={"label":LABELS[kind],"title":title,"summary":detail}
    return re.sub(r"{{(\w+)}}",lambda m:html.escape(fields[m[1]]),page)


@lru_cache(maxsize=24)
def render_png(page):
    from playwright.sync_api import sync_playwright
    fonts=subprocess.check_output(["fc-list",":lang=ko"],timeout=3)
    if not fonts.strip():
        raise RuntimeError("Korean font unavailable")
    with sync_playwright() as api:
        browser=api.chromium.launch(executable_path=os.getenv("MAPLEBOT_CHROMIUM") or shutil.which("chromium") or shutil.which("google-chrome"),
                                    timeout=10000)
        try:
            tab=browser.new_page(offline=True)
            tab.set_content(page,timeout=5000)
            tab.add_script_tag(path=str(ROOT/"html-to-image.js"))
            uri=tab.evaluate("""async () => {
                await document.fonts.ready;
                return htmlToImage.toPng(document.getElementById('card'),
                                         {pixelRatio:1.5,skipFonts:true});
            }""")
            data=base64.b64decode(uri.split(",",1)[1])
            if not data.startswith(b"\x89PNG") or len(data)>4000000:
                raise ValueError("Invalid card")
            return data
        finally:
            browser.close()


def decorate(view,kind,name,alt):
    import copy
    original=view
    view=discord.ui.LayoutView(timeout=None)
    for container in original.children:
        view.add_item(copy.deepcopy(container,{id(original):view}))
    box=view.children[0]
    items=list(box.children)
    # Keep the original link for server status, plus native links and warnings.
    if kind=="server":
        items=[x for x in items if isinstance(x,discord.ui.TextDisplay) and x.content.startswith("-#")]
        items.append(discord.ui.ActionRow(discord.ui.Button(label="MapleStatus",
                     url="https://maplestatus.info/ko/maplestory/korea")))
    elif kind=="update":
        pass
    elif kind=="event":
        items=items[1:]
    else:
        items=items[1:]
        if kind in ("now","sunday") and items and isinstance(items[0],discord.ui.TextDisplay):
            items=items[1:]
    box.clear_items()
    box.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://"+name,description=alt)))
    for item in items:
        box.add_item(item)
    return view


async def deliver(target,kind,view,*,edit=False,allowed_mentions):
    global retry_after
    method=target.edit if edit else target.send
    kwargs={"allowed_mentions":allowed_mentions}
    if ENABLED and time.monotonic()>=retry_after:
        try:
            values=summary(kind,view)
            page=document(kind,values)
            name="maple-"+hashlib.sha256(page.encode()).hexdigest()[:16]+".png"
            old=next((a for a in getattr(target,"attachments",[]) if a.filename==name),None) if edit else None
            if old is None:
                data=await asyncio.wait_for(asyncio.to_thread(render_png,page),20)
                attachment=discord.File(io.BytesIO(data),filename=name)
            else:
                attachment=old
            card=decorate(view,kind,name," · ".join(values[:2]))
            if card.total_children_count>40: raise ValueError("Component limit")
            if edit: kwargs["attachments"]=[attachment]
            else: kwargs["file"]=attachment
        except Exception as exc:
            retry_after=time.monotonic()+300
            log.warning("HTML card unavailable (%s), using native layout",type(exc).__name__)
        else:
            try:
                return await method(view=card,**kwargs)
            except discord.HTTPException as exc:
                if exc.status not in (400,403,413): raise
                log.warning("Card attachment rejected (%s), using native layout",exc.status)
    fallback={"attachments":[]} if edit and getattr(target,"attachments",None) else {}
    return await method(view=view,allowed_mentions=allowed_mentions,**fallback)
