import unittest
from unittest.mock import AsyncMock,patch
from datetime import datetime
from maplebot import cards
from maplebot.core import KST
from maplebot.boards import render
from maplebot.components import build_layout

class MaintenanceTitle(unittest.IsolatedAsyncioTestCase):
    async def test_title_and_no_alt(self):
        now=datetime(2027,1,2,tzinfo=KST)
        row={"title":"(추가) [점검완료] 12/31(목) 챌린저스 월드 서버점검 (04:00~04:30)"}
        e=render("maintenance",[row],now,now)[0]
        self.assertIn(">챌린저스 월드 서버점검<",e.card_html)
        self.assertIn("04:00 – 04:30",e.card_html)
        target=AsyncMock()
        with patch.object(cards,"png",return_value=b"png"),patch.object(cards,"retry_at",0):
            await cards.publish("maintenance",target,False,e,build_layout("maintenance",[e]),None)
        kw=target.send.call_args.kwargs
        self.assertIsNone(kw["file"].description)
        self.assertFalse(kw["view"].to_components()[0]["items"][0].get("description"))

    def test_escape(self):
        html=cards.maintenance({"title":"점검 <img>"},"미확인",None,None,None)
        self.assertIn("&lt;img&gt;",html)
