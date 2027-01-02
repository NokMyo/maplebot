import unittest
import time
from unittest.mock import AsyncMock, MagicMock
from maplebot.inspection import URL, inspections
from maplebot.sources import Sources, SourceError
from maplebot.bot import MapleBot

HTML = """<li><a href="/News/Notice/Inspection/123"><em><img alt="[점검]"></em>
<span>[연장] 1/2 서버점검 (05:00~11:30)</span></a>
<div class="heart_date"><dl><dd>2027.01.02 </dd></dl></div></li>"""


class FallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session=MagicMock()
        response=self.session.get.return_value.__aenter__.return_value
        response.status=200
        response.text=AsyncMock(return_value=HTML)
        self.source=Sources(self.session,"secret",None)

    async def test_api_first(self):
        self.source.nexon=AsyncMock(return_value={"notice":[]})
        self.assertEqual(await self.source.fetch("maintenance"),[])
        self.session.get.assert_not_called()

    async def test_cooldown_without_key_leak(self):
        self.source.delay=300
        self.source.next_request=time.monotonic()+300
        rows=await self.source.fetch("maintenance")
        self.session.get.assert_any_call(URL,allow_redirects=False)
        self.assertEqual(self.session.get.call_args.kwargs,{"allow_redirects":False,"timeout":8})
        self.assertEqual(rows[0]["notice_id"],123)
        self.assertIn("11:30",rows[0]["title"])
        self.assertEqual(self.source.delay,300)

    async def test_same_notice_keeps_link_and_tracks_extension(self):
        bot=MapleBot("secret",":memory:")
        try:
            bot.sources=Sources(self.session,"secret",bot.store)
            old=inspections(HTML)[0]
            old["url"]="https://maplestory.nexon.com/News/Notice/All/123"
            old["title"]="1/2 서버점검 (05:00~10:00)"
            bot.sources.nexon=AsyncMock(side_effect=[{"notice":[old]}, TimeoutError()])
            await bot.snapshot("maintenance",True)
            await bot.snapshot("maintenance",True)
            row=bot.store.get_snapshot("maintenance")[0][0]
            self.assertEqual(row["url"],old["url"])
            self.assertIn("10:00",row["_previous_end"])
            self.assertFalse(bot.failed["maintenance"])
        finally:
            await bot.close()

    async def test_both_failed_keep_snapshot(self):
        bot=MapleBot("secret",":memory:")
        try:
            bot.sources=Sources(self.session,"secret",bot.store)
            bot.sources.nexon=AsyncMock(side_effect=SourceError("Nexon HTTP 429"))
            await bot.snapshot("maintenance",True)
            old=bot.store.get_snapshot("maintenance")
            self.session.get.return_value.__aenter__.return_value.text.return_value="<html>error</html>"
            await bot.snapshot("maintenance",True)
            self.assertTrue(bot.failed["maintenance"])
            self.assertEqual(old,bot.store.get_snapshot("maintenance"))
        finally:
            await bot.close()

    def test_reject_unrelated_page(self):
        with self.assertRaises(ValueError):
            inspections(HTML.replace('/News/', 'https://example.org/News/'))

    async def test_article_details(self):
        response=self.session.get.return_value.__aenter__.return_value
        response.text.side_effect=[HTML,'<div class="se-contents"><p>※ 일부 월드 제외</p><p>[작업 내역]</p><p>1) 서버 안정화</p><p>예정된 시간에 종료</p></div>']
        self.source.nexon=AsyncMock(side_effect=TimeoutError)
        rows=await self.source.fetch("maintenance")
        self.assertEqual(rows[0]["_details"],{"work":"서버 안정화","notes":"일부 월드 제외"})
