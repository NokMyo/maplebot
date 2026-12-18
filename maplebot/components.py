"""Native Discord Components V2 dashboards, using the same validated board data."""
from itertools import zip_longest
import re
import discord
from .boards import stamp

ui = discord.ui

def text(value):
    return ui.TextDisplay(value)

def separator():
    return ui.Separator()

def heading(embed):
    title=embed.title
    if not title: return None
    return text("## "+(f"[{title}]({embed.url})" if embed.url else title))

def warning(embed):
    if not embed.footer.text: return None
    value=embed.footer.text
    if embed.timestamp: value+=" · "+stamp(embed.timestamp)
    return text("-# "+value)

def server_body(embed):
    fields=embed.fields
    if not fields: return []
    children=[text(f"**{fields[0].name}**\n{fields[0].value}"),separator()]
    columns=[f.value.split("\n\n") for f in fields[1:-1] if f.inline]
    rows=[]
    for pair in zip_longest(*columns):
        for row in pair:
            if row: rows.append(row.replace("\n"," · ",1))
    for f in fields[1:-1]:
        if not f.inline: rows.append(f"**{f.name}**\n{f.value}")
    if rows: children.append(text("\n".join(rows)))
    children.extend([separator(),text("-# "+fields[-1].value.replace("\n","\n-# "))])
    return children

def event_body(description):
    sections=re.split(r"\n\n(?=\*\*(?:곧 종료|진행 중|진행 예정)\*\*\n)",description)
    result=[]
    for section in sections:
        if result: result.append(separator())
        result.append(text(section))
    return result

def maintenance_body(embed):
    timing=[f.value for f in embed.fields if f.inline]
    description=embed.description or ""
    if timing and "\n\n" in description:
        status,date=description.rsplit("\n\n",1)
        children=[text(status),separator(),text(f"**{date}**\n## "+" — ".join(timing))]
    else:
        children=[text(description)] if description else []
        if timing: children.extend([separator(),text("## "+" — ".join(timing))])
    details=[]
    for f in embed.fields:
        if f.inline or f.name=="공식 공지": continue
        if f.name in {"예정 시간 기준 진행률","점검 완료"}:
            percent,bar,relative=f.value.split("\n",2)
            details.append(f"**{f.name} · {percent}**\n{bar}\n-# {relative}")
        elif f.name=="점검 시작":
            details.append("-# "+f.value+" 점검 시작")
        else:
            details.append(f"**{f.name}**\n{f.value}")
    if details: children.extend([separator(),text("\n\n".join(details))])
    url=embed.url or "https://maplestory.nexon.com/News/Notice"
    label="공식 점검 공지 보기" if embed.url else "공식 공지 목록 보기"
    children.extend([separator(),ui.ActionRow(ui.Button(style=discord.ButtonStyle.link,label=label,url=url))])
    return children

def sunday_body(first):
    children=[]
    status,sep,schedule=(first.description or "").partition("\n\n")
    if status: children.append(text(status))
    if sep and schedule:
        date,_,rest=schedule.partition("\n")
        children.extend([separator(),text("## "+date.removeprefix("**").removesuffix("**")+("\n"+rest if rest else ""))])
    if first.image.url:
        children.extend([separator(),ui.MediaGallery(discord.MediaGalleryItem(first.image.url))])
    stale=warning(first)
    if stale: children.extend([separator(),stale])
    # Link buttons are native, not visual simulations. Keep the full-size CDN URL.
    buttons=[ui.Button(style=discord.ButtonStyle.link,
                       label="공식 이벤트 페이지" if first.url else "공식 이벤트 목록",
                       url=first.url or "https://maplestory.nexon.com/News/Event/Ongoing")]
    if first.image.url and len(first.image.url)<=512:
        buttons.append(ui.Button(style=discord.ButtonStyle.link,label="원본 이미지 보기",url=first.image.url))
    children.extend([separator(),ui.ActionRow(*buttons)])
    return children

def build_layout(kind,embeds):
    """No legacy embeds/content are sent with the returned view."""
    view=ui.LayoutView(timeout=None)
    for embed in embeds:
        children=[]
        title=text("## "+embed.title) if kind in {"maintenance","sunday"} and embed.title else heading(embed)
        if title: children.append(title)
        if kind=="maintenance":
            children.extend(maintenance_body(embed))
        elif kind=="sunday":
            children.extend(sunday_body(embed))
        elif kind=="event" and embed.description:
            children.append(separator())
            children.extend(event_body(embed.description))
        elif embed.description:
            children.append(text(embed.description))
        if kind=="server":
            children.extend(server_body(embed))
        if kind!="sunday":
            stale=warning(embed)
            if stale: children.extend([separator(),stale])
        if children:
            view.add_item(ui.Container(*children,accent_colour=embed.colour))
    if view.total_children_count>40 or view.content_length()>4000:
        raise ValueError("Components V2 dashboard exceeds Discord limits")
    return view

def retired_layout():
    return ui.LayoutView(timeout=None).add_item(text("자동 갱신이 중지된 상황판입니다."))
