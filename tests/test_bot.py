import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from maplebot.core import KST, Store
from maplebot.boards import render
from maplebot.bot import publish_board
NOW=datetime(2026,12,18,12,tzinfo=KST)
class Message:
    def __init__(self,i): self.id=i; self.pinned=False; self.edits=0
    async def edit(self,**kw): self.edits+=1
    async def pin(self,**kw): self.pinned=True
    async def unpin(self,**kw): self.pinned=False
class Channel:
    id=2
    def __init__(self): self.messages={}; self.sends=0
    async def send(self,**kw):
        self.sends+=1
        m=Message(self.sends); self.messages[m.id]=m; return m
    async def fetch_message(self,i): return self.messages[i]
class BoardTests(unittest.IsolatedAsyncioTestCase):
    async def test_repeat_publishing_edits_same_pinned_message(self):
        with tempfile.TemporaryDirectory() as d, Store(Path(d)/"test.db") as db:
            channel=Channel()
            embeds=render("event",[],NOW,NOW)
            original=await publish_board(db,1,"event",channel,embeds)
            repeat=await publish_board(db,1,"event",channel,embeds)
            self.assertEqual(original.id,repeat.id)
            self.assertEqual(channel.sends,1)
            self.assertEqual(original.edits,1)
            self.assertTrue(original.pinned)
            self.assertEqual(db.boards(),[(1,"event",2,original.id)])
    async def test_successful_nexon_boards_have_no_routine_footer(self):
        for kind,payload in (("event",[]),("update",[]),("maintenance",[]),("sunday",{"event":None,"images":[]})):
            with self.subTest(kind=kind):
                e=render(kind,payload,NOW,NOW)[0].to_dict()
                self.assertNotIn("footer",e)
                self.assertNotIn("timestamp",e)
    async def test_stale_data_is_not_presented_as_live(self):
        e=render("event",[],NOW,NOW,failed=True)[0].to_dict()
        self.assertIn("갱신 실패",e["footer"]["text"])
    async def test_sunday_embeds_original_poster(self):
        row={"title":"썬데이 메이플","url":"https://maplestory.nexon.com/News/Event/Ongoing/1425","date_event_start":"2026-12-20T00:00:00+09:00","date_event_end":"2026-12-20T23:59:59+09:00"}
        url="https://lwi.nexon.com/maplestory/2026/sunday.png"
        e=render("sunday",{"event":row,"images":[url]},NOW,NOW)[0].to_dict()
        self.assertEqual(e["image"]["url"],url)
        self.assertIn("진행 예정",e["description"])
