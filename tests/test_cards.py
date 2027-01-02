import unittest
from unittest.mock import AsyncMock,patch
import discord
from discord.http import handle_message_parameters
from maplebot import cards
from maplebot.components import build_layout
from maplebot.boards import render
from maplebot.now_board import now_layout
from test_design import NOW,probe,event,notice


def samples():
    data={
        "server":[{"info":{"_id":"login"},"data":[probe("login-1","Login")]}],
        "maintenance":[{"title":"12/18(금) 서버 점검(07:00~17:00)","date":"2026-12-17T00:00:00+09:00","url":"https://maplestory.nexon.com/News/Notice/123"}],
        "event":[event("겨울 이벤트",-2,3,1),event("새해 이벤트",2,20,2)],
        "sunday":{"event":event("썬데이 메이플",2,3,4),"images":[]},
        "update":[notice("1.2.345",NOW.isoformat(),1,["이벤트 안내"])]}
    for k,p in data.items():
        yield k,build_layout(k,render(k,p,NOW,NOW))
    yield "now",now_layout(None,NOW)


class CardTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_layouts(self):
        for kind,v in samples():
            with self.subTest(kind=kind):
                before=v.to_components()
                title,summary,color=cards.summary(kind,v)
                result=cards.decorate(v,kind,"test.png",title)
                self.assertEqual(before,v.to_components())
                with handle_message_parameters(view=result) as params:
                    self.assertIn("attachment://test.png",str(params.payload))
                self.assertIn(title,cards.document(kind,(title,summary,color)))

    async def test_cache_and_fallback(self):
        kind,v=next(samples())
        dest=AsyncMock()
        dest.attachments=[]
        mentions=discord.AllowedMentions.none()
        with patch.object(cards,"retry_after",0),patch.object(cards,"ENABLED",True),patch.object(cards,"render_png",return_value=b"test") as render_mock:
            await cards.deliver(dest,kind,v,allowed_mentions=mentions)
            dest.attachments=[dest.send.await_args.kwargs["file"]]
            await cards.deliver(dest,kind,v,edit=True,allowed_mentions=mentions)
            self.assertEqual(dest.edit.await_args.kwargs["attachments"],dest.attachments)
            self.assertEqual(render_mock.call_count,1)
            render_mock.side_effect=RuntimeError()
            await cards.deliver(dest,kind,v,allowed_mentions=mentions)
            self.assertIs(dest.send.await_args.kwargs["view"],v)

    def test_escape(self):
        self.assertNotIn("<script>",cards.document("now",("NOW","<script>","ffffff")))
