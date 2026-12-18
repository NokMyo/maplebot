"""Public, official MapleStory YouTube streams; no token or guessed broadcast times.

The selected streams tab lists replays and announced/current streams. For a
non-replay card we confirm the player metadata before claiming its status.
Nexon Live's official channel is a useful destination, but its raw page can
return a challenge; the confirmed per-video link here is always YouTube.
"""
import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

CHANNEL_ID = "UCU_hKD03cUTCvnOJpEmKvCg"
STREAMS_URL = "https://www.youtube.com/@MapleStoryKR/streams?hl=ko"
WATCH_URL = "https://www.youtube.com/watch?v="
NEXON_LIVE_URL = "https://live.nexon.com/channels/23"
KST = timezone(timedelta(hours=9))
HISTORY_LIMIT = 5


def _embedded_json(html, name):
    # Both strings occur in the public desktop HTML; decode one JSON object,
    # not arbitrary JavaScript, and fail rather than misreporting a challenge.
    match = re.search(r"\b(?:var\s+" + name + r"|window\s*\[\s*['\"]" + name + r"['\"]\s*\])\s*=\s*", html)
    if not match:
        raise ValueError(f"YouTube response missing {name}")
    data, _ = json.JSONDecoder().raw_decode(html[match.end():])
    if not isinstance(data, dict):
        raise ValueError("Invalid YouTube page data")
    return data


def _is_now(title):
    return bool(re.search(r"(?<!\w)(?:maple\s+now|메이플\s*(?:now|나우))(?!\w)", title, re.I))


def _thumbnail(images):
    candidates = []
    for item in images or []:
        url = item.get("url")
        if not isinstance(url, str):
            continue
        try:
            p = urlsplit(url)
            if (p.scheme != "https" or p.hostname not in {"i.ytimg.com", "img.youtube.com"}
                    or p.username is not None or p.password is not None or p.port not in (None, 443)):
                continue
        except ValueError:
            continue
        candidates.append((int(item.get("width", 0)), url))
    return max(candidates, default=(0, None))[1]


def _title_text(value):
    return value.get("simpleText") or "".join(x["text"] for x in value.get("runs", []))


def _cards(html):
    data = _embedded_json(html, "ytInitialData")
    if data.get("metadata", {}).get("channelMetadataRenderer", {}).get("externalId") != CHANNEL_ID:
        raise ValueError("Unexpected YouTube channel")
    try:
        tabs = data["contents"]["twoColumnBrowseResultsRenderer"]["tabs"]
        selected = [x["tabRenderer"] for x in tabs if x.get("tabRenderer", {}).get("selected")]
        if len(selected) != 1 or not selected[0]["endpoint"]["commandMetadata"]["webCommandMetadata"]["url"].rstrip("/").endswith("/streams"):
            raise ValueError("YouTube streams tab unavailable")
        contents = selected[0]["content"]["richGridRenderer"]["contents"]
        if not isinstance(contents, list) or not contents:
            raise ValueError("YouTube streams listing unavailable")
        count = 0
        rows = []
        for item in contents:
            if "continuationItemRenderer" in item:
                continue
            content = item["richItemRenderer"]["content"]
            if "lockupViewModel" in content:
                video = content["lockupViewModel"]
                if video.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO":
                    continue
                identifier = video["contentId"]
                title = video["metadata"]["lockupMetadataViewModel"]["title"]["content"]
                image = video["contentImage"]["thumbnailViewModel"]
                thumbnail = _thumbnail(image["image"]["sources"])
                badges = [b["thumbnailBadgeViewModel"] for o in image.get("overlays", [])
                          for b in o.get("thumbnailBottomOverlayViewModel", {}).get("badges", [])
                          if "thumbnailBadgeViewModel" in b]
                replay = any(
                    b.get("badgeStyle") == "THUMBNAIL_OVERLAY_BADGE_STYLE_DEFAULT"
                    and re.fullmatch(r"\d+(?::\d{2}){1,2}", b.get("text", ""))
                    for b in badges
                ) and all(b.get("badgeStyle") == "THUMBNAIL_OVERLAY_BADGE_STYLE_DEFAULT" for b in badges)
            elif "videoRenderer" in content:
                # Older layouts still expose explicit duration/style.
                video = content["videoRenderer"]
                identifier = video["videoId"]
                title = _title_text(video["title"])
                thumbnail = _thumbnail(video["thumbnail"]["thumbnails"])
                overlays = [o["thumbnailOverlayTimeStatusRenderer"] for o in video.get("thumbnailOverlays", [])
                            if "thumbnailOverlayTimeStatusRenderer" in o]
                replay = not video.get("upcomingEventData") and bool(overlays) and all(
                    o.get("style") == "DEFAULT" and re.fullmatch(r"\d+(?::\d{2}){1,2}", _title_text(o.get("text", {})))
                    for o in overlays
                )
            else:
                raise ValueError("Unrecognized YouTube video renderer")
            count += 1
            if not isinstance(title, str) or not title or not re.fullmatch(r"[\w-]{11}", identifier, re.ASCII):
                raise ValueError("Invalid YouTube video card")
            if _is_now(title):
                rows.append((identifier, title, thumbnail, replay))
        if not count:
            raise ValueError("No readable video cards on official channel")
        return rows
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("Unrecognized YouTube streams page") from exc


def _day_from_title(title):
    match = re.search(r"\((\d{2}|\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})\)", title)
    if not match:
        return None
    year, month, day = map(int, match.groups())
    return datetime(year + 2000 if year < 100 else year, month, day, tzinfo=KST).isoformat()


def _iso(value):
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not parsed.tzinfo:
        raise ValueError("YouTube broadcast timestamp has no timezone")
    return parsed.astimezone(KST).isoformat()


def _row(identifier, title, thumbnail, start, status, date_only=False):
    url = WATCH_URL + identifier
    return {"id": identifier, "title": title, "thumbnail": thumbnail, "start": start,
            "status": status, "date_only": date_only, "url": url, "youtube_url": url}


def _watch_row(html, identifier, title, thumbnail):
    data = _embedded_json(html, "ytInitialPlayerResponse")
    video = data.get("videoDetails", {})
    microformat = data.get("microformat", {}).get("playerMicroformatRenderer", {})
    if (video.get("videoId") != identifier or video.get("channelId") != CHANNEL_ID
            or microformat.get("externalChannelId") != CHANNEL_ID):
        raise ValueError("Unverified YouTube broadcast")
    details = microformat.get("liveBroadcastDetails", {})
    start = _iso(details.get("startTimestamp"))
    end = _iso(details.get("endTimestamp"))
    playability = data.get("playabilityStatus", {})
    slate = (playability.get("liveStreamability", {}).get("liveStreamabilityRenderer", {})
             .get("offlineSlate", {}).get("liveStreamOfflineSlateRenderer", {}))
    if details.get("isLiveNow") is True and not end:
        status = "live"
    elif details.get("isLiveNow") is False and end:
        status = "ended"
    elif playability.get("status") == "LIVE_STREAM_OFFLINE" and (start or slate.get("scheduledStartTime")) and not end:
        # A past scheduled time is not evidence of going live. Only the
        # explicit player isLiveNow flag can trigger a LIVE state.
        status = "scheduled"
        if not start:
            start = datetime.fromtimestamp(int(slate["scheduledStartTime"]), KST).isoformat()
    else:
        raise ValueError("Unconfirmed YouTube broadcast state")
    return _row(identifier, title, _thumbnail(microformat.get("thumbnail", {}).get("thumbnails")) or thumbnail,
                start, status)


async def _html(session, url):
    async with session.get(url, allow_redirects=False) as response:
        if response.status != 200:
            raise RuntimeError(f"YouTube broadcast source HTTP {response.status}")
        return await response.text()


async def fetch_now(session):
    """Return latest five official Maple NOW replays and the next/current broadcast.

    Channel parsing errors, non-200 responses and uncertain live metadata
    propagate so the caller can retain its last snapshot and show a failure
    rather than a misleading 'no schedule'.
    """
    cards = _cards(await _html(session, STREAMS_URL))
    history, current = [], []
    watches = []
    seen = set()
    for identifier, title, thumbnail, replay in cards:
        if identifier in seen:
            continue
        seen.add(identifier)
        date = _day_from_title(title)
        if replay and date:
            history.append(_row(identifier, title, thumbnail, date, "ended", True))
        else:
            # Fetch non-replay metadata even if the channel card says LIVE;
            # cached thumbnails and titles alone must not create pings.
            async def detail(identifier=identifier, title=title, thumbnail=thumbnail):
                page = await _html(session, WATCH_URL + identifier + "&hl=ko")
                return _watch_row(page, identifier, title, thumbnail)
            watches.append(detail())
    for row in await asyncio.gather(*watches):
        (history if row["status"] == "ended" else current).append(row)
    history.sort(key=lambda row: row["start"] or "")
    # Prefer actual LIVE over a future announced stream. Otherwise show the
    # earliest scheduled broadcast, never a guessed future date.
    current.sort(key=lambda row: (row["status"] != "live", row["start"] or ""))
    return {"history": history[-HISTORY_LIMIT:], "current": current[0] if current else None}
