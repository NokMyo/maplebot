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
    if not embed.fields: return []
    timing=[]; rest=[]
    for f in embed.fields:
        if f.inline: timing.append(f"**{f.name}**  {f.value}")
        else: rest.append(f"**{f.name}**\n{f.value}")
    children=[]
    if timing: children.extend([separator(),text("\n".join(timing))])
    if rest: children.extend([separator(),text("\n\n".join(rest))])
    return children

def build_layout(kind,embeds):
    """No legacy embeds/content are sent with the returned view."""
    view=ui.LayoutView(timeout=None)
    for index,embed in enumerate(embeds):
        children=[]
        title=heading(embed)
        if title: children.append(title)
        if kind=="event" and embed.description:
            children.append(separator())
            children.extend(event_body(embed.description))
        elif embed.description:
            children.append(text(embed.description))
        if kind=="server":
            children.extend(server_body(embed))
        elif kind=="maintenance":
            children.extend(maintenance_body(embed))
        if kind=="sunday" and embed.image.url:
            url=embed.image.url
            if index==0 and len(url)<=600:
                children.append(text(f"[원본 이미지 보기]({url})"))
            if children: children.append(separator())
            children.append(ui.MediaGallery(discord.MediaGalleryItem(url)))
        stale=warning(embed)
        if stale: children.extend([separator(),stale])
        if children:
            # Separate single-image galleries avoid Discord's multi-image grid.
            if kind=="sunday" and index>0:
                for child in children: view.add_item(child)
            else:
                view.add_item(ui.Container(*children,accent_colour=embed.colour))
    if view.total_children_count>40 or view.content_length()>4000:
        raise ValueError("Components V2 dashboard exceeds Discord limits")
    return view

def retired_layout():
    return ui.LayoutView(timeout=None).add_item(text("자동 갱신이 중지된 상황판입니다."))
