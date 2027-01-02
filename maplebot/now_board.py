"""Maple NOW archive and latest card. State is independent of legacy boards."""
import json
import logging
from urllib.parse import urlsplit

import discord

from .boards import korean_date
from . import cards
from .components import text, separator
from .core import parse_time

log = logging.getLogger(__name__)
GOLD, ORANGE, RED, GRAY = 0xE9BD72, 0xEFA25F, 0xED646B, 0x80848E
NEXON = "https://live.nexon.com/channels/23"
YOUTUBE = "https://www.youtube.com/@MapleStoryKR"
NONE = discord.AllowedMentions.none()
EVERYONE = discord.AllowedMentions(everyone=True, users=False, roles=False, replied_user=False)


def alert_settings(store,guild):
    store.db.execute("""CREATE TABLE IF NOT EXISTS dashboard_alert_settings(
        guild INTEGER PRIMARY KEY, enabled INTEGER, mention INTEGER, channel INTEGER)""")
    return store.db.execute("SELECT enabled,mention,channel FROM dashboard_alert_settings WHERE guild=?",
                            (guild,)).fetchone() or (True,True,None)


async def send_alert(store,guild,source,content,*,broadcast=False):
    enabled,mention,target=alert_settings(store,guild)
    if not enabled:
        return False
    destination=source
    if target is not None:
        destination=source.guild.get_channel(target)
        if destination is None or destination.guild.id!=guild:
            log.warning("Unavailable alert channel %s in guild %s",target,guild)
            return False
        content=f"<#{source.id}> 채널이 업데이트 됏음ㅋ.."
    local=broadcast and destination.id==source.id
    if local:
        _dirty(store,guild,source.id)
    try:
        await destination.send(content=("@everyone " if mention else "")+content,
                               allowed_mentions=EVERYONE if mention else NONE,suppress_embeds=True)
    except (discord.HTTPException,TimeoutError):
        log.warning("Alert delivery uncertain for guild %s channel %s",guild,destination.id)
    return local


def _init(store):
    # Older releases know only the boards/snapshots tables. No incompatible rows
    # are placed in them; the archive and delivery ledger survive a rollback.
    with store.db:
        store.db.execute("""
            CREATE TABLE IF NOT EXISTS now_latest(
                guild INTEGER PRIMARY KEY, channel INTEGER NOT NULL,
                message INTEGER, current_data TEXT, dirty INTEGER NOT NULL DEFAULT 0
            )
        """)
        store.db.execute("""
            CREATE TABLE IF NOT EXISTS now_archive(
                guild INTEGER, channel INTEGER, event TEXT, message INTEGER NOT NULL,
                data TEXT NOT NULL, PRIMARY KEY(guild, channel, event)
            )
        """)
        store.db.execute("""
            CREATE TABLE IF NOT EXISTS now_retire(
                guild INTEGER, channel INTEGER, message INTEGER,
                PRIMARY KEY(guild,channel,message)
            )
        """)
        store.db.execute("""
            CREATE TABLE IF NOT EXISTS now_alerts(
                guild INTEGER, event TEXT, kind TEXT, PRIMARY KEY(guild,event,kind)
            )
        """)


def now_configs(store):
    _init(store)
    return store.db.execute("SELECT guild,channel,message FROM now_latest ORDER BY guild").fetchall()


def now_config(store, guild):
    _init(store)
    return store.db.execute("SELECT guild,channel,message FROM now_latest WHERE guild=?", (guild,)).fetchone()


def remove_now(store, guild):
    old = now_config(store, guild)
    with store.db:
        store.db.execute("DELETE FROM now_latest WHERE guild=?", (guild,))
    return old


def _url(value, hosts=None, limit=512):
    if not isinstance(value, str) or not value or len(value) > limit:
        return None
    if any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
        return None
    try:
        p = urlsplit(value)
        if p.scheme != "https" or not p.hostname or p.username is not None or p.password is not None or p.port not in (None,443):
            return None
        if hosts is not None and p.hostname not in hosts:
            return None
        return value
    except ValueError:
        return None


def _buttons(row, latest):
    row = row or {}
    raw = row.get("url")
    direct_nexon = _url(raw, {"live.nexon.com", "maplestory.nexon.com", "m.maplestory.nexon.com"})
    short_nexon = _url(row.get("nexon_url"), {"nexon.link"})
    nexon_url = (direct_nexon if not latest and direct_nexon and urlsplit(direct_nexon).path.startswith("/replays/")
                 else short_nexon or direct_nexon)
    youtube_url = (_url(row.get("youtube_url"), {"youtube.com","www.youtube.com","youtu.be","m.youtube.com"})
                   or _url(raw, {"youtube.com","www.youtube.com","youtu.be","m.youtube.com"}))
    links=[]
    if latest:
        links.append(("넥슨 라이브" if nexon_url is None or nexon_url.startswith(NEXON) else "넥슨 방송 보기", nexon_url or NEXON))
        links.append(("유튜브" if not youtube_url else "유튜브 방송 보기", youtube_url or YOUTUBE))
    else:
        if nexon_url and urlsplit(nexon_url).path.startswith("/replays/"):
            links.append(("넥슨 다시보기",nexon_url))
        elif nexon_url and urlsplit(nexon_url).hostname=="nexon.link":
            links.append(("넥슨 방송 링크",nexon_url))
        else:
            links.append(("전체 방송 목록",NEXON))
        if youtube_url:
            path=urlsplit(youtube_url).path
            direct = path == "/watch" or path.startswith(("/live/","/shorts/")) or urlsplit(youtube_url).hostname=="youtu.be"
            if direct:
                links.append(("유튜브 다시보기",youtube_url))
        # A channel link is not an individual replay. Do not advertise it as one.
        if not any("다시보기" in label for label,_ in links):
            return text("-# 다시보기 주소 미확인"), discord.ui.ActionRow(*[
                discord.ui.Button(style=discord.ButtonStyle.link,label=label,url=url) for label,url in links])
    return None, discord.ui.ActionRow(*[
        discord.ui.Button(style=discord.ButtonStyle.link,label=label,url=url) for label,url in links])


def _date(row, now):
    start=parse_time(row.get("start"))
    if not start:
        return "방송 날짜 미확인"
    date=korean_date(start,True)
    if start.year != now.year:
        date=f"{start.year}년 "+date
    return date if row.get("date_only") else date+f"\n{start:%H:%M} (KST)"


def _title(row):
    value=" ".join(str(row.get("title") or "Maple NOW").split())[:150]
    return discord.utils.escape_markdown(discord.utils.escape_mentions(value))


def now_layout(row, now, *, latest=True, failed=False, community_failed=False):
    title = "## Maple NOW" + (" · ◆ 최신" if latest else "")
    accent = GOLD if latest else GRAY
    children=[text(title)]
    if failed:
        # A previous LIVE observation is not evidence that the broadcast remains
        # live during an outage. Show only its previously confirmed details.
        children.append(text("**방송 정보 확인 불가**"))
        if row:
            children.append(text("-# 마지막 확인 정보"))
    elif not row:
        children.append(text("**일정 미공개**"))
    elif not latest:
        children.append(text("**방송 종료**"))
    elif row.get("status")=="live":
        accent=RED
        children.append(text("**● LIVE**"))
    else:
        start=parse_time(row.get("start"))
        delta=(start-now).total_seconds() if start and not row.get("date_only") else None
        if delta is not None and 0 <= delta <= 1800:
            accent=ORANGE
            children.append(text("**방송 30분 전**"))
        elif delta is not None and delta < 0:
            children.append(text("**방송 시작 확인 대기**"))
        else:
            children.append(text("**방송 예정**"))
    children.append(separator())
    if row:
        children.append(text("## "+_date(row,now)))
        if latest and not failed and row.get("status")=="scheduled":
            start=parse_time(row.get("start"))
            if start and not row.get("date_only") and start.date()>now.date():
                children.append(text(f"**D-{(start.date()-now.date()).days}**"))
        children.append(text(_title(row)))
        image=_url(row.get("thumbnail"),limit=2048)
        if image:
            children.extend([separator(),discord.ui.MediaGallery(discord.MediaGalleryItem(image))])
    elif failed:
        children.append(text("공식 방송 정보를 확인하는 중입니다."))
    else:
        children.append(text("## 예정된 방송 없음\n-# 공식 유튜브 방송 및 커뮤니티에 공개된 방송 일정이 없습니다."))
    if latest and not failed and community_failed:
        children.append(text("-# 커뮤니티 공지 확인 불가"))
    warning, links = _buttons(row,latest)
    if warning:
        children.append(warning)
    children.extend([separator(),links])
    return discord.ui.LayoutView(timeout=None).add_item(discord.ui.Container(*children,accent_colour=accent))


async def _fetch(channel, id):
    if id is None:
        return None
    try:
        return await channel.fetch_message(id)
    except discord.NotFound:
        return None


async def _pin(message):
    if not message.pinned:
        try:
            await message.pin(reason="Maple NOW 최신 상황판")
        except (discord.HTTPException, TimeoutError):
            log.warning("Cannot pin Maple NOW board %s",message.id)


async def _unpin(message):
    if message.pinned:
        try:
            await message.unpin(reason="Maple NOW 지난 방송")
        except (discord.HTTPException, TimeoutError):
            log.warning("Cannot unpin Maple NOW board %s",message.id)


async def pause_now(store,guild,channel,message_id=None):
    config=now_config(store,guild)
    if message_id is None:
        if not config or config[1]!=channel.id:
            return
        message_id=config[2]
    message=await _fetch(channel,message_id)
    if message:
        view=discord.ui.LayoutView(timeout=None).add_item(text("Maple NOW 자동 갱신이 중지된 상황판입니다."))
        await message.edit(view=view,attachments=[],allowed_mentions=NONE)
        await _unpin(message)


def _json(row):
    return json.dumps(row, ensure_ascii=False, sort_keys=True) if row is not None else None


def _dirty(store,guild,channel):
    with store.db:
        store.db.execute("UPDATE now_latest SET dirty=1 WHERE guild=? AND channel=?",(guild,channel))


def _same_event(row,previous):
    if not previous:
        return False
    if row.get("id")==previous.get("id"):
        return True
    if row.get("post_id") and row.get("post_id")==previous.get("post_id"):
        return True
    # Without an explicit post/video association, only link a community-only
    # card to a video with the same confirmed timestamp, never two video IDs.
    one_post=(str(row.get("id","")).startswith("community:") or
              str(previous.get("id","")).startswith("community:"))
    a=parse_time(row.get("start"))
    b=parse_time(previous.get("start"))
    return bool(one_post and a and a==b and not row.get("date_only") and not previous.get("date_only"))


def _alert_aliases(row):
    aliases={str(row["id"])}
    if row.get("post_id"):
        aliases.add("community:"+str(row["post_id"]))
        stamp=parse_time(row.get("post_start") or (row.get("start") if str(row["id"]).startswith("community:") else None))
        if stamp:
            aliases.add("community-time:"+stamp.isoformat())
    return aliases


def _claim_alert(store,guild,row,kind,previous=None):
    # Keep old video IDs in the ledger for rollback. Register every known alias
    # even if one was already reserved (community post -> upcoming video).
    aliases=_alert_aliases(row)
    if _same_event(row,previous):
        aliases.update(_alert_aliases(previous))
    aliases=sorted(aliases)
    slots=",".join("?" for _ in aliases)
    with store.db:
        # Acquire the SQLite write lock before checking aliases for this kind.
        store.db.execute("INSERT OR IGNORE INTO now_alerts VALUES(?,?,?)",
                         (guild,aliases[0],kind))
        inserted=store.db.execute("SELECT changes()").fetchone()[0]
        known=store.db.execute(
            "SELECT COUNT(*) FROM now_alerts WHERE guild=? AND kind=? AND event IN ("+slots+")",
            (guild,kind,*aliases)).fetchone()[0]
        # Backfill all previously claimed kinds, including scheduled when a
        # video is first observed LIVE, so legacy releases recognize its ID.
        kinds=store.db.execute("SELECT DISTINCT kind FROM now_alerts WHERE guild=? AND event IN ("+slots+")",
                               (guild,*aliases)).fetchall()
        store.db.executemany("INSERT OR IGNORE INTO now_alerts VALUES(?,?,?)",
                             [(guild,alias,k) for (k,) in kinds for alias in aliases])
    return bool(inserted and known==1)


async def _alert(store,guild,channel,row,now,previous=None):
    status=row.get("status")
    start=parse_time(row.get("start"))
    if status=="scheduled":
        if not start or row.get("date_only") or start < now:
            return False
        kind="scheduled"
        content="메이플 NOW 방송 일정이 공개되었습니다.\n**"+_date(row,now).replace("\n"," ")+"**"
    elif status=="live":
        kind="live"
        link=(_url(row.get("youtube_url"),{"www.youtube.com","youtube.com","youtu.be","m.youtube.com"})
              or _url(row.get("url"),{"live.nexon.com","www.youtube.com","youtube.com","youtu.be","m.youtube.com"})
              or _url(row.get("nexon_url"),{"nexon.link"})
              or NEXON)
        content=f"메이플 NOW 방송이 시작되었습니다.\n[방송 시청하기]({link})"
    else:
        return False
    if not _claim_alert(store,guild,row,kind,previous):
        return False
    return await send_alert(store,guild,channel,content,broadcast=True)


def _retain_community(row,previous):
    if not _same_event(row,previous):
        return row
    keys=("post_id","post_url","post_start","nexon_url","youtube_url","thumbnail")
    return {**{k:previous[k] for k in keys if previous.get(k)},
            **{k:v for k,v in row.items() if v is not None or k not in keys}}


def _keep_precision(row,previous):
    """A replay card can contain only a day; retain known time on that day."""
    if (not row.get("date_only") or not previous or previous.get("date_only")
            or not _same_event(row,previous)):
        return row
    day=parse_time(row.get("start"))
    confirmed=parse_time(previous.get("start"))
    if day and confirmed and day.date()==confirmed.date():
        return {**row,"start":previous["start"],"date_only":False}
    return row


async def _archive(store,guild,channel,row,now,existing=None,reuse=None):
    encoded=_json(row)
    if existing and existing[1]==encoded:
        return False
    old=await _fetch(channel,existing[0]) if existing else None
    view=now_layout(row,now,latest=False)
    if old:
        await cards.deliver(old,"now",view,edit=True,allowed_mentions=NONE)
        _save_archive(store,guild,channel.id,row,old.id,encoded)
        return False
    if reuse:
        await cards.deliver(reuse,"now",view,edit=True,allowed_mentions=NONE)
        await _unpin(reuse)
        with store.db:
            _write_archive(store,guild,channel.id,row,reuse.id,encoded)
            store.db.execute("UPDATE now_latest SET message=NULL,dirty=1 WHERE guild=? AND channel=?",(guild,channel.id))
        return True
    _dirty(store,guild,channel.id)
    message=await cards.deliver(channel,"now",view,allowed_mentions=NONE)
    try:
        _save_archive(store,guild,channel.id,row,message.id,encoded)
    except Exception:
        await _remove_previous(message)
        raise
    return True


def _write_archive(store,guild,channel,row,message,encoded):
    store.db.execute("INSERT OR REPLACE INTO now_archive VALUES(?,?,?,?,?)",
                     (guild,channel,str(row["id"]),message,encoded))


def _save_archive(store,guild,channel,row,message,encoded):
    with store.db:
        _write_archive(store,guild,channel,row,message,encoded)


async def _remove_previous(message):
    if message is None:
        return True
    try:
        await message.delete()
        return True
    except discord.NotFound:
        return True
    except (discord.HTTPException,TimeoutError):
        # A transient delete failure must not strand an obsolete "latest" card.
        # If both delete and edit fail, retain the pending retirement for retry.
        view=discord.ui.LayoutView(timeout=None).add_item(text("이전 Maple NOW 상황판입니다."))
        try:
            await message.edit(view=view,attachments=[],allowed_mentions=NONE)
            await _unpin(message)
            return not message.pinned
        except discord.NotFound:
            return True
        except (discord.HTTPException,TimeoutError):
            log.warning("Could not retire previous Maple NOW board %s",message.id)
            return False


async def _finish_retirements(store,guild,channel):
    pending=store.db.execute("SELECT message FROM now_retire WHERE guild=? AND channel=?",
                             (guild,channel.id)).fetchall()
    for (id,) in pending:
        try:
            old=await _fetch(channel,id)
            retired=await _remove_previous(old)
        except (discord.HTTPException,TimeoutError):
            retired=False
        if retired:
            with store.db:
                store.db.execute("DELETE FROM now_retire WHERE guild=? AND channel=? AND message=?",
                                 (guild,channel.id,id))


async def publish_now(store,guild,channel,payload,now,failed=False):
    """Publish archive, one-time alerts, then one authoritative latest card.

    The caller serializes operations with its bot lock. On source failure use
    the last confirmed row but never emit transition notifications.
    """
    _init(store)
    await _finish_retirements(store,guild,channel)
    state=store.db.execute("SELECT channel,message,current_data,dirty FROM now_latest WHERE guild=?",(guild,)).fetchone()
    same=state is not None and state[0]==channel.id
    old=await _fetch(channel,state[1]) if same else None
    previous=json.loads(state[2]) if state and state[2] else None
    dirty=bool(same and state[3])
    change=None
    if failed or payload is None:
        current=previous or (payload or {}).get("current")
        failed=True
    else:
        current=payload.get("current")
        if current:
            current=_retain_community(current,previous)
        history={str(row["id"]):row for row in payload.get("history",[]) if row.get("status")=="ended"}
        if current and current.get("status")=="ended":
            history[str(current["id"])]=current
            current=None
        if current:
            history.pop(str(current["id"]),None)
        # Canonical source order is oldest first. Sorting also makes migration
        # robust to source order changes.
        history=sorted(history.values(),key=lambda row:(row.get("start") or "",str(row["id"])))
        for row in history:
            existing=store.db.execute("SELECT message,data FROM now_archive WHERE guild=? AND channel=? AND event=?",
                                      (guild,channel.id,str(row["id"]))).fetchone()
            # Prefer a known exact start over a date-only replay card, provided
            # the official calendar day and broadcast identity still match.
            confirmed=json.loads(existing[1]) if existing else previous
            row=_retain_community(_keep_precision(row,confirmed),confirmed)
            reuse=old if not existing and not dirty and previous and previous.get("id")==row.get("id") else None
            added=await _archive(store,guild,channel,row,now,existing,reuse)
            if reuse:
                old=None
            dirty=dirty or added
        if current:
            announced=await _alert(store,guild,channel,current,now,previous)
            dirty=announced or dirty
            if same and previous and not announced and not payload.get("community_error"):
                fields=("title","start","date_only")
                if current["id"]==previous["id"]:
                    fields+=("youtube_url","nexon_url","url")
                if previous.get("status")==current.get("status") and any(
                        previous.get(k)!=current.get(k) for k in fields):
                    change="방송 정보가 변경됐어요."
        elif payload.get("community_error"):
            failed=True
            if previous and not any(_same_event(row,previous) for row in history):
                current=previous
        if same and previous and not current and any(_same_event(r,previous) for r in history):
            change="방송이 종료됐어요."
    if change and not state[3]:
        dirty=await send_alert(store,guild,channel,f"메이플 NOW {change}",broadcast=True) or dirty
    view=now_layout(current,now,failed=failed,community_failed=bool((payload or {}).get("community_error")))
    if old is None or dirty:
        latest=await cards.deliver(channel,"now",view,allowed_mentions=NONE)
        try:
            with store.db:
                store.db.execute("INSERT OR REPLACE INTO now_latest VALUES(?,?,?,?,0)",
                                 (guild,channel.id,latest.id,_json(current)))
                if old is not None:
                    store.db.execute("INSERT OR IGNORE INTO now_retire VALUES(?,?,?)",(guild,channel.id,old.id))
        except Exception:
            await _remove_previous(latest)
            raise
        await _finish_retirements(store,guild,channel)
        await _pin(latest)
    else:
        latest=old
        await cards.deliver(latest,"now",view,edit=True,allowed_mentions=NONE)
        with store.db:
            store.db.execute("UPDATE now_latest SET current_data=?,dirty=0 WHERE guild=?",(_json(current),guild))
        await _pin(latest)
    return latest
