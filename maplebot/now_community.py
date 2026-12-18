"""Official MapleStory community notices, merged with confirmed streams.

A dated announcement can establish a schedule but never prove a stream is
LIVE or has ended. Only the existing official YouTube streams source does.
"""
import asyncio
import json
import re
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from .now_source import CHANNEL_ID, HISTORY_LIMIT, KST, WATCH_URL, _embedded_json, _html, _is_now, fetch_now

POSTS_URL = "https://www.youtube.com/@MapleStoryKR/posts?hl=ko"
BROWSE_URL = "https://www.youtube.com/youtubei/v1/browse"
POST_URL = "https://www.youtube.com/post/"
MAX_PAGES = 6
COMMUNITY_TIMEOUT = 45
_VIDEO_ID = re.compile(r"[\w-]{11}", re.ASCII)
_POST_ID = re.compile(r"[\w-]{16,64}", re.ASCII)
_NEXON_URL = re.compile(r"https://nexon\.link/[A-Za-z0-9_-]+")
_DATE = re.compile(
    r"(?:(?P<year>\d{4})\s*년\s*(?P<month>\d{1,2})\s*월\s*(?P<day>\d{1,2})\s*일"
    r"|(?P<year2>\d{4})[./-]\s*(?P<month2>\d{1,2})[./-]\s*(?P<day2>\d{1,2})\.?)"
    r"\s*(?:\([월화수목금토일](?:요일)?\)\s*)?"
    r"(?P<ampm>오전|오후)?\s*(?P<hour>\d{1,2})\s*"
    r"(?::\s*(?P<minute1>\d{2})|시\s*(?:(?P<minute2>\d{1,2})\s*분)?)"
    r"\s*(?:\(KST\)|KST)?\s*",
    re.I,
)
_SCHEDULE = re.compile(r"^\s*[-•▶✅]*\s*방송\s*(?:일정|일시|시간)\s*[:：]\s*(.+)\s*$", re.M)
_NEXON_LABEL = re.compile(r"^\s*[-•▶✅]*\s*넥슨\s*라이브(?:\s*(?:시청|방송|바로가기|링크))*\s*[:：]\s*(.*)$", re.M)
_YOUTUBE_LABEL = re.compile(r"^\s*[-•▶✅]*\s*(?:공식\s*)?유튜브(?:\s*(?:시청|방송|바로가기|링크))*\s*[:：]\s*(.*)$", re.M)


def _date(value):
    match = _DATE.fullmatch(value)
    if not match:
        return None
    fields = match.groupdict()
    try:
        year, month, day = (int(fields[k] or fields[k + "2"]) for k in ("year", "month", "day"))
        hour = int(fields["hour"])
        if fields["ampm"]:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if fields["ampm"] == "오후" else 0)
        return datetime(year, month, day, hour, int(fields["minute1"] or fields["minute2"] or 0), tzinfo=KST)
    except ValueError:
        return None


def _endpoint_url(endpoint):
    url = endpoint.get("urlEndpoint", {}).get("url")
    if not url:
        video_id = endpoint.get("watchEndpoint", {}).get("videoId", "")
        return WATCH_URL + video_id if _VIDEO_ID.fullmatch(video_id) else None
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme == "https" and parsed.netloc == "www.youtube.com" and parsed.path == "/redirect":
            values = parse_qs(parsed.query).get("q", [])
            return values[0] if len(values) == 1 else None
        return url
    except ValueError:
        return None


def _post_text(content):
    if isinstance(content.get("simpleText"), str):
        value = content["simpleText"]
        return value, value
    runs = content.get("runs", [])
    if not isinstance(runs, list):
        raise ValueError("Invalid community post text")
    plain, linked = [], []
    for run in runs:
        value = run["text"]
        if not isinstance(value, str):
            raise ValueError("Invalid community post text")
        plain.append(value)
        endpoint = _endpoint_url(run.get("navigationEndpoint", {}))
        # If a displayed URL disagrees with its navigation target, do not trust
        # either link. For normal descriptive text, use the explicit endpoint.
        if endpoint and value.startswith("http") and endpoint != value:
            linked.append("")
        else:
            linked.append(endpoint or value)
    return "".join(plain), "".join(linked)


def _video_url(url):
    try:
        p = urlsplit(url)
        if p.scheme != "https" or p.fragment:
            return None
        if p.netloc in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
            if p.path == "/watch":
                values = parse_qs(p.query).get("v", [])
                identifier = values[0] if len(values) == 1 else ""
            elif p.path.startswith("/live/"):
                identifier = p.path.removeprefix("/live/")
            else:
                return None
        elif p.netloc == "youtu.be":
            identifier = p.path.lstrip("/")
        else:
            return None
        return WATCH_URL + identifier if _VIDEO_ID.fullmatch(identifier) else None
    except ValueError:
        return None


def _unique_link(text, label, validate):
    urls = set()
    for match in label.finditer(text):
        value = match.group(1).strip()
        valid = validate(value)
        if valid:
            urls.add(valid)
    return next(iter(urls)) if len(urls) == 1 else None


def _nexon_url(value):
    return value if _NEXON_URL.fullmatch(value) else None


def _post_row(post):
    if post.get("authorEndpoint", {}).get("browseEndpoint", {}).get("browseId") != CHANNEL_ID:
        return None
    identifier = post.get("postId", "")
    if not isinstance(identifier, str) or not _POST_ID.fullmatch(identifier):
        raise ValueError("Invalid official YouTube community post ID")
    text, link_text = _post_text(post.get("contentText", {}))
    # A product/update/showcase post mentioning dates or a generic nexon.link
    # is not a Maple NOW notice. Require explicit broadcast wording plus a
    # separate, unambiguous dated broadcast schedule label.
    if not _is_now(text) or not re.search(r"송출|생중계|방송\s*(?:예정|진행|안내|일정|일시)", text):
        return None
    if re.search(r"(?:Maple\s+Now|메이플\s*(?:now|나우))\]?[가이은는]?\s*다시보기", text, re.I):
        return None
    starts = {_date(match.group(1)) for match in _SCHEDULE.finditer(text)}
    if len(starts) != 1 or None in starts:
        return None
    start = next(iter(starts))
    nexon = _unique_link(link_text, _NEXON_LABEL, _nexon_url)
    youtube = _unique_link(link_text, _YOUTUBE_LABEL, _video_url)
    return {"id": "community:" + identifier, "post_id": identifier, "post_url": POST_URL + identifier,
            "event_key": "maple-now:" + start.date().isoformat(),
            "title": "Maple NOW", "thumbnail": None, "start": start.isoformat(), "date_only": False,
            "status": "scheduled", "url": youtube, "youtube_url": youtube, "nexon_url": nexon}


def _validate_channel(data):
    if data.get("metadata", {}).get("channelMetadataRenderer", {}).get("externalId") != CHANNEL_ID:
        raise ValueError("Unexpected YouTube community channel")


def _items(items):
    if not isinstance(items, list) or not items:
        raise ValueError("YouTube community listing unavailable")
    rows, next_token, count = [], None, 0
    for item in items:
        if "continuationItemRenderer" in item:
            command = item["continuationItemRenderer"]["continuationEndpoint"]["continuationCommand"]
            if command.get("request") != "CONTINUATION_REQUEST_TYPE_BROWSE":
                raise ValueError("Unrecognized YouTube community continuation")
            next_token = command["token"]
            if not isinstance(next_token, str) or not next_token:
                raise ValueError("Invalid YouTube community continuation")
        elif "backstagePostThreadRenderer" in item:
            post = item["backstagePostThreadRenderer"]["post"]["backstagePostRenderer"]
            count += 1
            row = _post_row(post)
            if row:
                rows.append(row)
        else:
            raise ValueError("Unrecognized YouTube community renderer")
    if not count:
        raise ValueError("No readable YouTube community posts")
    return rows, next_token


def _initial_posts(html):
    data = _embedded_json(html, "ytInitialData")
    try:
        _validate_channel(data)
        tabs = data["contents"]["twoColumnBrowseResultsRenderer"]["tabs"]
        selected = [tab["tabRenderer"] for tab in tabs if tab.get("tabRenderer", {}).get("selected")]
        if len(selected) != 1:
            raise ValueError("YouTube community tab unavailable")
        tab = selected[0]
        tab_url = tab["endpoint"]["commandMetadata"]["webCommandMetadata"]["url"].rstrip("/")
        if not tab_url.endswith(("/posts", "/community")):
            raise ValueError("YouTube community tab unavailable")
        sections = tab["content"]["sectionListRenderer"]["contents"]
        items = [item for section in sections for item in section["itemSectionRenderer"]["contents"]]
        return _items(items)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("Unrecognized YouTube community page") from exc


def _more_posts(data):
    try:
        _validate_channel(data)
        actions = [endpoint["appendContinuationItemsAction"] for endpoint in data["onResponseReceivedEndpoints"]
                   if "appendContinuationItemsAction" in endpoint]
        if len(actions) != 1 or actions[0]["targetId"] != "backstage-item-section":
            raise ValueError("Unrecognized YouTube community continuation")
        return _items(actions[0]["continuationItems"])
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("Invalid YouTube community continuation response") from exc


def _config(html, name):
    match = re.search(r'"' + name + r'"\s*:\s*', html)
    return json.JSONDecoder().raw_decode(html[match.end():])[0] if match else None


async def fetch_community(session):
    """Inspect recent official community posts and bounded pagination.

    Continuation uses YouTube's public WEB context provided by this very HTML
    response, not a user account, credentials or hard-coded API key.
    """
    html = await _html(session, POSTS_URL)
    rows, token = _initial_posts(html)
    seen_tokens = set()
    for _ in range(MAX_PAGES - 1):
        # One extra notice is enough for an upcoming event plus five replays.
        if not token or len({row["event_key"] for row in rows}) >= HISTORY_LIMIT + 1:
            break
        if token in seen_tokens:
            raise ValueError("Repeated YouTube community continuation")
        seen_tokens.add(token)
        context = _config(html, "INNERTUBE_CONTEXT")
        if not isinstance(context, dict) or not isinstance(context.get("client"), dict):
            raise ValueError("Missing YouTube community continuation context")
        key = _config(html, "INNERTUBE_API_KEY")
        params = {"prettyPrint": "false"}
        if isinstance(key, str):
            params["key"] = key
        async with session.post(BROWSE_URL, params=params,
                                json={"context": context, "continuation": token},
                                headers={"Origin": "https://www.youtube.com"},
                                allow_redirects=False) as response:
            if response.status != 200:
                raise RuntimeError(f"YouTube community source HTTP {response.status}")
            page = json.loads(await response.text())
        new, token = _more_posts(page)
        rows.extend(new)
    return rows


def _row_start(row):
    value = row.get("start")
    if not value:
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return date.astimezone(KST) if date.tzinfo is not None else None
    except (ValueError, AttributeError):
        return None


def _same_day(video, post):
    a, b = _row_start(video), _row_start(post)
    return a is not None and b is not None and a.date() == b.date()


def _matches(videos, notices):
    """Resolve one notice to at most one video; never share a link by date.

    Direct video identity wins, then unique exact timestamps, then a unique
    same-day pair (with at most two hours' tolerance for known stream times).
    A date-only replay can use its matching notice's published schedule.
    """
    matched, used_posts = {}, set()
    for i, video in enumerate(videos):
        direct = [post for post in notices if post.get("youtube_url")
                  and video.get("youtube_url") == post["youtube_url"]]
        if direct:
            matched[i] = direct[0]
            used_posts.update(post["post_id"] for post in direct)
    for exact in (True, False):
        options = {}
        for i, video in enumerate(videos):
            if i in matched:
                continue
            start = _row_start(video)
            if start is None:
                continue
            day_videos = [v for v in videos if _same_day(video, v)]
            day_posts = [p for p in notices if _same_day(video, p)]
            for post in day_posts:
                if post["post_id"] in used_posts or post.get("youtube_url"):
                    continue
                difference = abs((start - _row_start(post)).total_seconds())
                if exact:
                    eligible = not video.get("date_only") and difference == 0
                else:
                    eligible = (len(day_videos) == len(day_posts) == 1
                                and (video.get("date_only") or difference <= 7200))
                if eligible:
                    options.setdefault(i, []).append(post)
        for i, choices in options.items():
            if len(choices) != 1:
                continue
            post = choices[0]
            if sum(any(p["post_id"] == post["post_id"] for p in other)
                   for other in options.values()) != 1:
                continue
            matched[i] = post
            used_posts.add(post["post_id"])
    return matched


def _merge_row(video, post, ambiguous_day=False):
    row = dict(video)
    start = _row_start(video)
    if start and not ambiguous_day:
        row["event_key"] = "maple-now:" + start.date().isoformat()
    if not post:
        return row
    for key in ("post_id", "post_url", "nexon_url"):
        if post.get(key):
            row[key] = post[key]
    row["post_start"] = post["start"]
    if row.get("date_only") or not row.get("start"):
        row.update(start=post["start"], date_only=False)
        if not ambiguous_day:
            row["event_key"] = post["event_key"]
    return row


def _merge(streams, notices, now):
    # Avoid duplicate post IDs returned at page boundaries.
    notices = list({row["post_id"]: row for row in reversed(notices)}.values())[::-1]
    stream = streams.get("current")
    videos = streams["history"] + ([stream] if stream else [])
    matches = _matches(videos, notices)
    merged = [_merge_row(row, matches.get(i), sum(_same_day(row, v) for v in videos) > 1)
              for i, row in enumerate(videos)]
    history = merged[:len(streams["history"])]
    current = merged[-1] if stream else None
    if current and current["status"] == "live":
        return {"current": current, "history": history}
    # A historical announcement cannot imply a current event. Similarly an
    # announcement matching any known ended stream is never a fresh schedule.
    candidates = [row for row in notices if _row_start(row) >= now
                  and not any((row["youtube_url"] == video.get("youtube_url") if row.get("youtube_url")
                               else _same_day(video, row)) for video in videos)]
    if current and (not candidates or (_row_start(current) and _row_start(current) >= now)):
        candidates.append(current)
    candidates.sort(key=lambda row: (_row_start(row) or datetime.max.replace(tzinfo=KST),
                                     str(row["id"])))
    return {"current": candidates[0] if candidates else None, "history": history}


async def fetch_combined_now(session, *, now=None):
    """Combine official notices with confirmed video status; fail closed.

    A failed streams lookup always propagates: text announcements cannot prove
    live status. A failed community lookup cannot imply 'schedule unpublished';
    the result flags this uncertainty while retaining confirmed video rows.
    """
    streams, notices = await asyncio.gather(
        fetch_now(session), asyncio.wait_for(fetch_community(session), COMMUNITY_TIMEOUT),
        return_exceptions=True)
    if isinstance(streams, BaseException):
        raise streams
    if isinstance(notices, BaseException):
        if not isinstance(notices, Exception):
            raise notices
        result = _merge(streams, [], now or datetime.now(KST))
        result["community_error"] = True
        return result
    return _merge(streams, notices, now or datetime.now(KST))
