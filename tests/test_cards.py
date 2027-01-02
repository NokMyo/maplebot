import unittest
from unittest.mock import AsyncMock, patch
from datetime import datetime, timedelta
from maplebot import cards
from maplebot.boards import render
from maplebot.components import build_layout
from maplebot.core import KST, remember_extensions, this_week

NOW = datetime(2027,1,3,9,tzinfo=KST)


def notice(hour):
    return {"title":f"1/3 서버 점검(05:00~{hour}:00)", "notice_id":1, "date":NOW.isoformat()}


def card(row,now=NOW):
    return render("maintenance",[row],now,now)[0].card_html


class CardTests(unittest.IsolatedAsyncioTestCase):
    def test_copy(self):
        e=render("maintenance",[],NOW,NOW)[0]
        self.assertEqual(e.description,"최근 점검 공지가 없어요.")
        self.assertIn(e.description,e.card_html)
        self.assertIn("아직 완료 공지 안뜸 ㅋ",card(notice(9)))
        self.assertNotIn("100%",card(notice(9)))

    def test_repeated_extension(self):
        a,b,c,d=map(notice,[10,11,11,13])
        for old,new in [(a,b),(b,c),(c,d)]:
            remember_extensions([new],[old],NOW)
        self.assertIn("<del>10:00</del>",card(c))
        self.assertIn("<del>11:00</del>",card(d))
        self.assertIn("50%",card(d))
        self.assertIn("점검 완료",card({**d,"title":"[완료] "+d["title"]}))
        self.assertIn("점검 취소",card({**d,"title":"[취소] "+d["title"]}))

    def test_korea_week_boundary(self):
        self.assertTrue(this_week(NOW,NOW-timedelta(days=6)))
        self.assertFalse(this_week(NOW,NOW+timedelta(hours=15)))

    async def test_original_poster_and_edit(self):
        url="https://lwi.nexon.com/2027/sun.png"
        row={"title":"썬데이 메이플","date_event_start":NOW.isoformat(),"date_event_end":NOW.isoformat()}
        e=render("sunday",{"event":row,"images":[url]},NOW,NOW)[0]
        self.assertIn("1월 3일 (일)",e.card_html)
        target=AsyncMock()
        target.attachments=[]
        with patch.object(cards,"poster",return_value="data:image/png;base64,AAAA"), patch.object(cards,"png",return_value=b"png") as png,patch.object(cards,"retry_at",0):
            await cards.publish("sunday",target,True,e,build_layout("sunday",[e]),None)
        kwargs=target.edit.call_args.kwargs
        self.assertEqual(len(kwargs["attachments"]),1)
        components=kwargs["view"].to_components()
        self.assertEqual(len(components),2)
        self.assertIsNone(kwargs["attachments"][0].description)
        self.assertFalse(components[0]["items"][0].get("description"))
        self.assertIn("data:image/png",png.call_args.args[1])
        self.assertEqual(components[-1]["type"],1)

    async def test_failed_download_keeps_old_card(self):
        from types import SimpleNamespace
        row={"date_event_start":NOW.isoformat()}
        e=render("sunday",{"event":row,"images":["https://lwi.nexon.com/new.png"]},NOW,NOW)[0]
        target=AsyncMock()
        target.attachments=[SimpleNamespace(filename="sunday-old.png")]
        with patch.object(cards,"poster",side_effect=TimeoutError):
            with self.assertRaisesRegex(RuntimeError,"preserving"):
                await cards.publish("sunday",target,True,e,build_layout("sunday",[e]),None)
        target.edit.assert_not_awaited()

    async def test_age_only_does_not_notify(self):
        from maplebot.bot import board_alert
        from maplebot.core import Store
        from types import SimpleNamespace
        message=SimpleNamespace(id=1,jump_url="url")
        payload={"event":{"date_event_start":NOW.isoformat()},"images":["https://lwi.nexon.com/a.png"]}
        with Store(":memory:") as store, patch("maplebot.bot.send_alert") as send:
            for weeks in (0,1,2):
                e=render("sunday",payload,NOW,NOW+timedelta(weeks=weeks))
                await board_alert(store,1,"sunday",None,message,e)
            send.assert_not_awaited()
            payload["images"]=["https://lwi.nexon.com/b.png"]
            await board_alert(store,1,"sunday",None,message,render("sunday",payload,NOW,NOW))
            send.assert_awaited_once()
