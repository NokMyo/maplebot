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

    def test_dates_and_percentage(self):
        start=datetime(2026,12,31,23,tzinfo=KST)
        end=datetime(2027,1,1,1,tzinfo=KST)
        for state,percent in [("완료 공지","100%"),("공지 기준 점검 시간","50%")]:
            html=cards.maintenance({"title":"서버 점검"},state,start,end,datetime(2027,1,1,tzinfo=KST))
            self.assertIn("12월 31일 (목)",html)
            self.assertIn("1월 1일 (금)",html)
            self.assertIn(f"<span>{percent}</span>",html)
            for label in ("공지 기준","예정 시간 기준","공식 완료 공지 확인"):
                self.assertNotIn(label,html)

    def test_shared_time_layout(self):
        start=datetime(2027,1,7,5,tzinfo=KST)
        end=start.replace(hour=10)
        cases=[("점검 예정",4,False),("점검 진행 중",8,True),("긴급 점검",8,True),
               ("점검 연장",8,True),("점검 취소",8,False),("종료 확인 중",11,False),
               ("점검 완료",11,True)]
        for label,hour,has_bar in cases:
            with self.subTest(label=label):
                row={"title":"긴급 점검" if label=="긴급 점검" else "서버 점검"}
                if label=="점검 연장":
                    row["_previous_end"]=end.replace(hour=9).isoformat()
                state={"점검 취소":"취소 공지","점검 완료":"완료 공지"}.get(label,label)
                html=cards.maintenance(row,state,start,end,start.replace(hour=hour))
                self.assertIn(label,html)
                self.assertEqual(html.count("1월 7일 (목)"),2)
                self.assertLess(html.index('class="days"'),html.index('class="clock"'))
                self.assertEqual('class="track ' in html,has_bar)
                for text in ("공지 기준","예정 시간 기준","공식 완료 공지 확인"):
                    self.assertNotIn(text,html)
