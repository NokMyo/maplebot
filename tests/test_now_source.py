import json
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from maplebot import now_source


CHANNEL = "UCU_hKD03cUTCvnOJpEmKvCg"
KST = ZoneInfo("Asia/Seoul")


def script(name, data):
    return "<html><script>var " + name + " = " + json.dumps(data) + ";</script></html>"


def card(identifier, title, badge="1:54:11", style="THUMBNAIL_OVERLAY_BADGE_STYLE_DEFAULT"):
    return {"richItemRenderer": {"content": {"lockupViewModel": {
        "contentId": identifier,
        "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
        "metadata": {"lockupMetadataViewModel": {"title": {"content": title}}},
        "contentImage": {"thumbnailViewModel": {
            "image": {"sources": [
                {"url": f"https://i.ytimg.com/vi/{identifier}/hq720.jpg?small", "width": 360},
                {"url": f"https://i.ytimg.com/vi/{identifier}/hq720.jpg?large", "width": 720},
            ]},
            "overlays": [{"thumbnailBottomOverlayViewModel": {"badges": [
                {"thumbnailBadgeViewModel": {"text": badge, "badgeStyle": style}}
            ]}}],
        }},
    }}}}


def channel(*cards, channel_id=CHANNEL):
    return script("ytInitialData", {
        "metadata": {"channelMetadataRenderer": {"externalId": channel_id}},
        "contents": {"twoColumnBrowseResultsRenderer": {"tabs": [
            {"tabRenderer": {"selected": True, "endpoint": {"commandMetadata": {
                "webCommandMetadata": {"url": "/@MapleStoryKR/streams"}
            }}, "content": {"richGridRenderer": {"contents": list(cards)}}}}
        ]}},
    })


def watch(identifier, title, broadcast, status="OK", scheduled=None):
    playability = {"status": status}
    if scheduled is not None:
        playability["liveStreamability"] = {"liveStreamabilityRenderer": {
            "offlineSlate": {"liveStreamOfflineSlateRenderer": {"scheduledStartTime": str(scheduled)}}
        }}
    return script("ytInitialPlayerResponse", {
        "playabilityStatus": playability,
        "videoDetails": {"videoId": identifier, "channelId": CHANNEL, "title": title, "isLiveContent": True},
        "microformat": {"playerMicroformatRenderer": {
            "externalChannelId": CHANNEL, "liveBroadcastDetails": broadcast,
            "thumbnail": {"thumbnails": [
                {"url": f"https://i.ytimg.com/vi/{identifier}/maxresdefault.jpg", "width": 1280}
            ]}
        }}
    })


class Response:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def text(self):
        return self.body


class Session:
    def __init__(self, channel_html, watch_pages=None):
        self.channel_html = channel_html
        self.watch_pages = watch_pages or {}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        if "/streams" in url:
            return Response(self.channel_html)
        if "watch?v=" in url:
            return Response(self.watch_pages[url.split("watch?v=", 1)[1].split("&", 1)[0]])
        raise AssertionError(url)


class NowSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_official_replays_are_individual_sorted_and_unmodified(self):
        session = Session(channel(
            card("c007WfNpeUw", "2026 MapleStory WINTER SHOWCASE - SELECTION"),
            card("3Dv6YPfzog8", "Maple Now | 김창섭 디렉터 (26.11.12)"),
            card("ABCDEFGHIJK", "Maple Now | 김창섭 디렉터 (26.10.15)"),
        ))
        result = await now_source.fetch_now(session)
        self.assertIsNone(result["current"])
        self.assertEqual([x["id"] for x in result["history"]], ["ABCDEFGHIJK", "3Dv6YPfzog8"])
        row = result["history"][-1]
        self.assertTrue(row["date_only"])
        self.assertEqual(row["start"], "2026-11-12T00:00:00+09:00")
        self.assertEqual(row["youtube_url"], "https://www.youtube.com/watch?v=3Dv6YPfzog8")
        self.assertEqual(row["thumbnail"], "https://i.ytimg.com/vi/3Dv6YPfzog8/hq720.jpg?large")
        self.assertEqual(row["status"], "ended")
        self.assertEqual(len(session.calls), 1)

    async def test_schedule_and_live_use_same_id_exact_timestamp(self):
        identifier = "ABCDEFGHIJK"
        title = "Maple Now | 김창섭 디렉터"
        upcoming = channel(card(identifier, title, "예정", "THUMBNAIL_OVERLAY_BADGE_STYLE_UPCOMING"))
        session = Session(upcoming, {identifier: watch(
            identifier, title, {"isLiveNow": False, "startTimestamp": "2027-01-14T08:00:00Z"},
            "LIVE_STREAM_OFFLINE", scheduled=1799913600,
        )})
        row = (await now_source.fetch_now(session))["current"]
        self.assertEqual(row["id"], identifier)
        self.assertEqual(row["status"], "scheduled")
        self.assertEqual(row["start"], "2027-01-14T17:00:00+09:00")
        self.assertEqual(row["thumbnail"], f"https://i.ytimg.com/vi/{identifier}/maxresdefault.jpg")
        session.watch_pages[identifier] = watch(identifier, title, {"isLiveNow": True, "startTimestamp": "2027-01-14T08:01:00Z"})
        row = (await now_source.fetch_now(session))["current"]
        self.assertEqual(row["status"], "live")
        self.assertEqual(row["id"], identifier)
        session.watch_pages[identifier] = watch(identifier, title, {"isLiveNow": False, "startTimestamp": "2027-01-14T08:01:00Z", "endTimestamp": "2027-01-14T09:00:00Z"})
        result = await now_source.fetch_now(session)
        self.assertIsNone(result["current"])
        self.assertEqual(result["history"][0]["status"], "ended")
        self.assertEqual(result["history"][0]["id"], identifier)

    async def test_an_unknown_non_replay_state_is_not_mistaken_for_no_schedule(self):
        identifier = "ABCDEFGHIJK"
        title = "Maple NOW"
        session = Session(channel(card(identifier, title, "예정")), {identifier: watch(identifier, title, {})})
        with self.assertRaises(ValueError):
            await now_source.fetch_now(session)

    async def test_challenge_or_wrong_channel_or_missing_tab_are_failures(self):
        for html in ("<title>Just a moment</title>", channel(channel_id="wrong"), script("ytInitialData", {"metadata": {"channelMetadataRenderer": {"externalId": CHANNEL}}})):
            with self.subTest(html=html[:30]):
                with self.assertRaises(ValueError):
                    await now_source.fetch_now(Session(html))

    async def test_history_is_bounded(self):
        rows = [card(f"AAAAAAAAAA{i}", f"Maple Now | 김창섭 디렉터 (26.{i:02d}.15)") for i in range(6, 0, -1)]
        result = await now_source.fetch_now(Session(channel(*rows)))
        self.assertEqual(len(result["history"]), 5)
        self.assertEqual(result["history"][0]["id"], "AAAAAAAAAA2")

    async def test_past_start_alone_does_not_mean_live(self):
        identifier = "ABCDEFGHIJK"
        title = "Maple Now | 김창섭 디렉터"
        session = Session(channel(card(identifier, title, "예정")), {identifier: watch(
            identifier, title, {"isLiveNow": False, "startTimestamp": "2020-01-01T08:00:00Z"}, "LIVE_STREAM_OFFLINE", 1577865600
        )})
        self.assertEqual((await now_source.fetch_now(session))["current"]["status"], "scheduled")

    async def test_no_maple_now_among_known_other_streams_is_successful_empty(self):
        self.assertEqual(await now_source.fetch_now(Session(channel(card("c007WfNpeUw", "2026 MapleStory WINTER SHOWCASE - SELECTION")))), {"current": None, "history": []})

    async def test_korean_maple_now_title_is_recognized(self):
        result = await now_source.fetch_now(Session(channel(
            card("3Dv6YPfzog8", "메이플 나우 | 김창섭 디렉터 (26.11.12)")
        )))
        self.assertEqual([row["id"] for row in result["history"]], ["3Dv6YPfzog8"])
