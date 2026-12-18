import json
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, patch

from maplebot import now_community as community
from maplebot.now_source import KST, CHANNEL_ID

POST = "UgkxvOif0CHDOqTwogQVzGuG8t4uxJ1cy3LD"
VIDEO = "3Dv6YPfzog8"
NOTICE = (
    "용사님들 안녕하세요, 메이플스토리입니다.\n"
    "금일 17시 넥슨 라이브와 유튜브에서 [Maple Now]가 동시 송출됩니다.\n\n"
    "- 방송 플랫폼: 넥슨 라이브 & 공식 유튜브\n"
    "- 넥슨 라이브: https://nexon.link/1aD\n"
    "- 방송 일정: 2026년 11월 12일 17시"
)
NOW = datetime(2026, 11, 10, 12, tzinfo=KST)


def post(text=NOTICE, identifier=POST, author=CHANNEL_ID, runs=None):
    return {"backstagePostThreadRenderer": {"post": {"backstagePostRenderer": {
        "postId": identifier,
        "authorEndpoint": {"browseEndpoint": {"browseId": author}},
        "contentText": {"runs": runs or [{"text": text}]},
    }}}}


def token(value):
    return {"continuationItemRenderer": {"continuationEndpoint": {
        "continuationCommand": {"token": value, "request": "CONTINUATION_REQUEST_TYPE_BROWSE"}
    }}}


def data(*items, author=CHANNEL_ID):
    return {
        "metadata": {"channelMetadataRenderer": {"externalId": author}},
        "contents": {"twoColumnBrowseResultsRenderer": {"tabs": [{"tabRenderer": {
            "selected": True,
            "endpoint": {"commandMetadata": {"webCommandMetadata": {"url": "/@MapleStoryKR/posts"}}},
            "content": {"sectionListRenderer": {"contents": [
                {"itemSectionRenderer": {"contents": list(items)}}
            ]}},
        }}]}},
    }


def html(*items, author=CHANNEL_ID):
    return ("<script>var ytInitialData = " + json.dumps(data(*items, author=author)) +
            ';</script><script>ytcfg.set({"INNERTUBE_CONTEXT":{"client":{"clientVersion":"2.20261217.00.00","clientName":"WEB","hl":"ko","gl":"KR"}}});</script>')


def continuation(*items):
    return {"metadata": {"channelMetadataRenderer": {"externalId": CHANNEL_ID}},
            "onResponseReceivedEndpoints": [{"appendContinuationItemsAction": {
                "targetId": "backstage-item-section", "continuationItems": list(items)
            }}]}


def video(start="2026-11-12T00:00:00+09:00", status="ended", date_only=True, identifier=VIDEO):
    return {"id": identifier, "title": "Maple Now | 김창섭 디렉터", "start": start,
            "status": status, "date_only": date_only, "thumbnail": "thumb",
            "url": "https://www.youtube.com/watch?v=" + identifier,
            "youtube_url": "https://www.youtube.com/watch?v=" + identifier}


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
    def __init__(self, first, continuations=None):
        self.first = first
        self.continuations = continuations or {}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        return Response(self.first)

    def post(self, url, **kwargs):
        key = kwargs["json"]["continuation"]
        self.calls.append(key)
        return Response(json.dumps(self.continuations[key]))


class ParseTests(unittest.TestCase):
    def test_real_notice(self):
        rows, next_token = community._initial_posts(html(post()))
        self.assertIsNone(next_token)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["status"], "scheduled")
        self.assertEqual(row["start"], "2026-11-12T17:00:00+09:00")
        self.assertEqual(row["nexon_url"], "https://nexon.link/1aD")
        self.assertEqual(row["post_id"], POST)
        self.assertEqual(row["id"], "community:" + POST)
        self.assertIsNone(row["youtube_url"])

    def test_date_formats(self):
        for date, expected in (
            ("2026년 11월 12일(목) 오후 5시 30분", "17:30"),
            ("2026.11.12 (목) 17:30", "17:30"),
            ("2026/11/12 오전 12시", "00:00"),
            ("2026-11-12 오후 12시", "12:00"),
            ("2026년 11월 12일 17시", "17:00"),
        ):
            with self.subTest(date=date):
                rows, _ = community._initial_posts(html(post(NOTICE.rsplit(": ", 1)[0] + ": " + date)))
                self.assertEqual(rows[0]["start"], f"2026-11-12T{expected}:00+09:00")

    def test_unsafe_or_unrelated_rows_never_schedule(self):
        for text in (
            NOTICE.replace("[Maple Now]", "[WINTER SHOWCASE]"),
            NOTICE.replace("2026년 ", ""),
            NOTICE.replace("17시", "25시"),
            NOTICE.replace("- 방송 일정:", "- 이벤트 신청 기간:"),
            NOTICE.replace("2026년 11월 12일", "2026년 2월 30일"),
            NOTICE.replace("가 동시 송출됩니다", " 다시보기입니다"),
            NOTICE + "\n- 방송 일정: 2026년 11월 13일 17시",
        ):
            with self.subTest(text=text):
                rows, _ = community._initial_posts(html(post(text)))
                self.assertEqual(rows, [])
        self.assertEqual(community._initial_posts(html(post(author="wrong")))[0], [])

    def test_link_scope_and_endpoint_validation(self):
        for url in ("https://nexon.link.evil.test/1aD", "https://evil.test/nexon.link/1aD",
                    "https://nexon.link/1aD?fake=1", "http://nexon.link/1aD"):
            rows, _ = community._initial_posts(html(post(NOTICE.replace("https://nexon.link/1aD", url))))
            self.assertIsNone(rows[0]["nexon_url"])
        rows, _ = community._initial_posts(html(post(NOTICE.replace("- 넥슨 라이브:", "- 상품 구매:"))))
        self.assertIsNone(rows[0]["nexon_url"])
        left, right = NOTICE.split("https://nexon.link/1aD")
        runs = [{"text": left}, {"text": "방송 보기", "navigationEndpoint": {"urlEndpoint": {
            "url": "https://www.youtube.com/redirect?event=backstage_event&q=https%3A%2F%2Fnexon.link%2F1aD"
        }}}, {"text": right}]
        self.assertEqual(community._initial_posts(html(post(runs=runs)))[0][0]["nexon_url"],
                         "https://nexon.link/1aD")

    def test_invalid_source(self):
        for page in ("Challenge", html(post(), author="wrong"), html()):
            with self.subTest(page=page[:30]), self.assertRaises(ValueError):
                community._initial_posts(page)

    def test_direct_youtube_identifier(self):
        row = community._initial_posts(html(post(NOTICE + "\n- 유튜브: https://youtu.be/" + VIDEO)))[0][0]
        self.assertEqual(row["youtube_url"], "https://www.youtube.com/watch?v=" + VIDEO)


class FetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_continuation_yields_real_notice(self):
        session = Session(html(post(" unrelated"), token("next")), {"next": continuation(post())})
        rows = await community.fetch_community(session)
        self.assertEqual([row["post_id"] for row in rows], [POST])
        self.assertEqual(session.calls, [community.POSTS_URL, "next"])

    async def test_community_only_future_and_stale(self):
        rows = community._initial_posts(html(post()))[0]
        with patch.object(community, "fetch_now", AsyncMock(return_value={"current": None, "history": []})), \
             patch.object(community, "fetch_community", AsyncMock(return_value=rows)):
            self.assertEqual((await community.fetch_combined_now(None, now=NOW))["current"]["id"],
                             "community:" + POST)
            self.assertIsNone((await community.fetch_combined_now(None, now=datetime(2026,11,13,tzinfo=KST)))["current"])

    async def test_merge_replay_and_live(self):
        rows = community._initial_posts(html(post()))[0]
        for current in (False, True):
            v = video(status="live", date_only=False, start="2026-11-12T17:01:00+09:00") if current else video()
            streams = {"current": v if current else None, "history": [] if current else [v]}
            with patch.object(community, "fetch_now", AsyncMock(return_value=streams)), \
                 patch.object(community, "fetch_community", AsyncMock(return_value=rows)):
                merged = await community.fetch_combined_now(None, now=datetime(2026,11,12,17,2,tzinfo=KST))
            row = merged["current"] if current else merged["history"][0]
            self.assertEqual(row["id"], VIDEO)
            self.assertEqual(row["post_id"], POST)
            self.assertEqual(row["nexon_url"], "https://nexon.link/1aD")
            self.assertEqual(row["status"], v["status"])
            self.assertEqual(row["start"], v["start"] if current else "2026-11-12T17:00:00+09:00")
            self.assertEqual(row["thumbnail"], "thumb")
            self.assertFalse(row["date_only"])

    async def test_ambiguous_same_day_is_not_linked_or_promoted(self):
        rows = community._initial_posts(html(post()))[0]
        a, b = video(), video(identifier="ABCDEFGHIJK")
        with patch.object(community, "fetch_now", AsyncMock(return_value={"current": None, "history": [a, b]})), \
             patch.object(community, "fetch_community", AsyncMock(return_value=rows)):
            merged = await community.fetch_combined_now(None, now=NOW)
        self.assertIsNone(merged["current"])
        self.assertTrue(all(not row.get("post_id") for row in merged["history"]))

    async def test_direct_or_exact_time_match_beats_same_day_ambiguity(self):
        a = video(start="2026-11-12T17:00:00+09:00", date_only=False)
        b = video(identifier="ABCDEFGHIJK")
        for text in (NOTICE, NOTICE + "\n- 유튜브: https://youtu.be/" + VIDEO):
            rows = community._initial_posts(html(post(text)))[0]
            with patch.object(community, "fetch_now", AsyncMock(return_value={"current": None, "history": [a,b]})), \
                 patch.object(community, "fetch_community", AsyncMock(return_value=rows)):
                merged = await community.fetch_combined_now(None, now=NOW)
            self.assertEqual(merged["history"][0]["post_id"], POST)
            self.assertNotIn("post_id", merged["history"][1])

    async def test_distant_same_day_time_not_linked(self):
        rows = community._initial_posts(html(post()))[0]
        a = video(start="2026-11-12T07:00:00+09:00", date_only=False)
        with patch.object(community, "fetch_now", AsyncMock(return_value={"current": None, "history": [a]})), \
             patch.object(community, "fetch_community", AsyncMock(return_value=rows)):
            merged = await community.fetch_combined_now(None, now=NOW)
        self.assertIsNone(merged["current"])
        self.assertNotIn("post_id", merged["history"][0])


    async def test_community_failure_is_not_no_schedule(self):
        for current in (None, video(status="live")):
            with patch.object(community, "fetch_now", AsyncMock(return_value={"current": current, "history": []})), \
                 patch.object(community, "fetch_community", AsyncMock(side_effect=ValueError("challenge"))):
                if current:
                    merged = await community.fetch_combined_now(None, now=NOW)
                    self.assertEqual(merged["current"]["status"], "live")
                    self.assertIn("community_error", merged)
                else:
                    merged = await community.fetch_combined_now(None, now=NOW)
                    self.assertIsNone(merged["current"])
                    self.assertTrue(merged["community_error"])

    async def test_community_failure_retains_confirmed_history(self):
        v = video()
        with patch.object(community, "fetch_now", AsyncMock(return_value={"current": None, "history": [v]})), \
             patch.object(community, "fetch_community", AsyncMock(side_effect=ValueError("challenge"))):
            merged = await community.fetch_combined_now(None, now=NOW)
            self.assertEqual(merged["history"][0]["id"], v["id"])
            self.assertTrue(merged["community_error"])


    async def test_future_explicit_different_video_same_day_not_suppressed(self):
        notice=community._initial_posts(html(post(NOTICE + "\n- 유튜브: https://youtu.be/ABCDEFGHIJK")))[0]
        old=video(start="2026-11-12T09:00:00+09:00",date_only=False)
        result=community._merge({"current":None,"history":[old]},notice,datetime(2026,11,12,12,tzinfo=KST))
        self.assertEqual(result["current"]["youtube_url"],"https://www.youtube.com/watch?v=ABCDEFGHIJK")

    async def test_overdue_video_does_not_hide_new_future_announcement(self):
        notice=community._initial_posts(html(post()))[0]
        overdue=video(start="2026-11-11T17:00:00+09:00",status="scheduled",date_only=False)
        result=community._merge({"current":overdue,"history":[]},notice,datetime(2026,11,12,12,tzinfo=KST))
        self.assertEqual(result["current"]["post_id"],POST)

if __name__ == "__main__":
    unittest.main()
