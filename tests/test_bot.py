import tempfile
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from maplebot.core import KST, Store
from maplebot.boards import render
from maplebot.bot import MapleBot, publish_board
from types import SimpleNamespace
import discord
NOW=datetime(2026,12,18,12,tzinfo=KST)
class Message:
    def __init__(self,i,channel,**kw):
        self.id=i; self.channel=channel; self.pinned=False; self.edits=0
        self.flags=SimpleNamespace(components_v2="view" in kw)
        self.embeds=kw.get("embeds",[]); self.view=kw.get("view")
        self.jump_url=f"https://discord.com/channels/1/2/{i}"
    async def edit(self,**kw):
        if self.flags.components_v2 and ("embeds" in kw or "content" in kw):
            raise AssertionError("V2 message cannot become legacy")
        self.edits+=1; self.embeds=kw.get("embeds",[]); self.view=kw.get("view")
    async def pin(self,**kw):
        if self.channel.fail_pin: raise discord.Forbidden(SimpleNamespace(status=403,reason="Forbidden"),"pin")
        self.pinned=True
    async def unpin(self,**kw): self.pinned=False
    async def delete(self): self.channel.messages.pop(self.id)
class Channel:
    id=2
    guild=SimpleNamespace(id=1)
    def __init__(self): self.messages={}; self.sends=0; self.fail_pin=False
    async def send(self,**kw):
        self.sends+=1
        m=Message(self.sends,self,**kw); self.messages[m.id]=m; return m
    async def fetch_message(self,i): return self.messages[i]
def layout_text(message): return json.dumps(message.view.to_components(),ensure_ascii=False)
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
            self.assertTrue(original.flags.components_v2)
            self.assertIsNotNone(original.view)
            self.assertEqual(db.boards(),[(1,"event",2,original.id)])
    async def test_migration_replaces_only_once_and_preserves_pin_and_config(self):
        with tempfile.TemporaryDirectory() as d, Store(Path(d)/"db") as db:
            ch=Channel(); embeds=render("event",[],NOW,NOW)
            legacy=await publish_board(db,1,"event",ch,embeds,components=False)
            v2=await publish_board(db,1,"event",ch,embeds)
            self.assertNotEqual(legacy.id,v2.id)
            self.assertTrue(v2.flags.components_v2 and v2.pinned)
            self.assertNotIn(legacy.id,ch.messages)
            self.assertEqual(db.boards(),[(1,"event",2,v2.id)])
            restored=await publish_board(db,1,"event",ch,embeds,components=False)
            self.assertFalse(restored.flags.components_v2)
            self.assertTrue(restored.pinned)
            self.assertEqual(list(ch.messages),[restored.id])
            self.assertEqual(db.boards(),[(1,"event",2,restored.id)])
    async def test_failed_pin_keeps_original_board(self):
        with tempfile.TemporaryDirectory() as d, Store(Path(d)/"db") as db:
            ch=Channel(); embeds=render("event",[],NOW,NOW)
            old=await publish_board(db,1,"event",ch,embeds,components=False)
            ch.fail_pin=True
            with self.assertRaises(discord.Forbidden):
                await publish_board(db,1,"event",ch,embeds)
            self.assertEqual(db.boards(),[(1,"event",2,old.id)])
            self.assertTrue(old.pinned)
            self.assertEqual(list(ch.messages),[old.id])
    async def test_replacement_cancellation_cleans_up_and_preserves_authoritative_pin(self):
        import asyncio
        with tempfile.TemporaryDirectory() as d, Store(Path(d)/"db") as db:
            ch=Channel(); embeds=render("event",[],NOW,NOW)
            old=await publish_board(db,1,"event",ch,embeds,components=False)
            async def interrupted(**kw):
                old.pinned=False
                raise asyncio.CancelledError()
            old.unpin=interrupted
            with self.assertRaises(asyncio.CancelledError):
                await publish_board(db,1,"event",ch,embeds)
            self.assertTrue(old.pinned)
            self.assertEqual(list(ch.messages),[old.id])
            self.assertEqual(db.boards(),[(1,"event",2,old.id)])
    async def test_failed_database_commit_restores_old_pin(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d, Store(Path(d)/"db") as db:
            ch=Channel(); embeds=render("event",[],NOW,NOW)
            old=await publish_board(db,1,"event",ch,embeds,components=False)
            with patch.object(db,"put_board",side_effect=OSError("DB failure")):
                with self.assertRaises(OSError):
                    await publish_board(db,1,"event",ch,embeds)
            self.assertTrue(old.pinned)
            self.assertEqual(list(ch.messages),[old.id])
            self.assertEqual(db.boards(),[(1,"event",2,old.id)])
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
        self.assertIn("◆ 이번주!",e["description"])

class InstallTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_v2_payload_does_not_replace_cached_snapshot(self):
        from unittest.mock import patch
        now=datetime.now(KST)
        old=[{"title":"저장된 이벤트","date_event_start":(now-timedelta(days=1)).isoformat(),"date_event_end":(now+timedelta(days=1)).isoformat()}]
        class Source:
            async def fetch(self,*args,**kwargs): return []
        with tempfile.TemporaryDirectory() as d:
            bot=MapleBot("key",Path(d)/"db")
            try:
                bot.sources=Source(); bot.store.put_snapshot("event",old,now)
                with patch("maplebot.bot.build_layout",side_effect=ValueError("invalid V2")):
                    result=await bot.snapshot("event",force=True)
                self.assertEqual(bot.store.get_snapshot("event")[0],old)
                self.assertIn("저장된 이벤트",result[0].description)
                self.assertIn("갱신 실패",result[0].footer.text)
            finally: await bot.close()
    async def test_install_refreshes_even_when_recent_snapshot_exists(self):
        now=datetime.now(KST)
        old={"title":"이전 이벤트","date_event_start":(now-timedelta(days=1)).isoformat(),"date_event_end":(now+timedelta(days=1)).isoformat()}
        fresh={**old,"title":"최신 이벤트"}
        class Source:
            async def fetch(self,kind,**kwargs): return [fresh]
        class Response:
            async def defer(self,**kwargs): pass
        class Followup:
            async def send(self,content,**kwargs): self.content=content
        with tempfile.TemporaryDirectory() as d:
            bot=MapleBot("test-key",Path(d)/"db")
            try:
                bot.sources=Source()
                bot.store.put_snapshot("event",[old],now)
                bot.last_attempt["event"]=now
                channel=Channel()
                guild=SimpleNamespace(id=1,me=object())
                channel.guild=guild
                channel.permissions_for=lambda member: discord.Permissions(view_channel=True,send_messages=True,embed_links=True,read_message_history=True)
                interaction=SimpleNamespace(guild=guild,response=Response(),followup=Followup())
                await bot.tree.get_command("설치").callback(interaction,discord.app_commands.Choice(name="이벤트",value="event"),channel)
                message=channel.messages[1]
                self.assertIn("최신 이벤트",layout_text(message))
                self.assertNotIn("이전 이벤트",layout_text(message))
                self.assertTrue(message.pinned)
                self.assertIn("설치 완료",interaction.followup.content)
            finally:
                await bot.close()

class UpdateCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_application_owner_can_enqueue_update_and_rollback(self):
        from maplebot.update_control import Control, initial_state, read_json
        import time
        class Response:
            async def send_message(self,content,**kwargs): self.content=content
            async def defer(self,**kwargs): pass
        class Followup:
            async def send(self,content,**kwargs): self.content=content
        with tempfile.TemporaryDirectory() as d:
            bot=MapleBot("key",Path(d)/"db")
            try:
                bot.update_control=Control(Path(d)/".updates")
                state=initial_state("b"*40)
                state.update(previous="a"*40,rollback_until=time.time()+3600)
                bot.update_control.save(state)
                bot.owner_id=42
                async def application_info(): return SimpleNamespace(team=None,owner=SimpleNamespace(id=42))
                bot.application_info=application_info
                for command in ("업데이트","롤백"):
                    denied=SimpleNamespace(user=SimpleNamespace(id=12),response=Response(),followup=Followup())
                    await bot.tree.get_command(command).callback(denied)
                    self.assertIn("소유자",denied.followup.content)
                    self.assertFalse(bot.update_control.request.exists())
                allowed=SimpleNamespace(user=SimpleNamespace(id=42),response=Response(),followup=Followup())
                await bot.tree.get_command("롤백").callback(allowed)
                self.assertIn("접수",allowed.followup.content)
                self.assertEqual(read_json(bot.update_control.request)["kind"],"rollback")
                self.assertEqual(read_json(bot.update_control.request)["user"],42)
            finally: await bot.close()

    async def test_ready_and_result_notification_are_persisted(self):
        from maplebot.update_control import Control, initial_state, read_json
        with tempfile.TemporaryDirectory() as d:
            bot=MapleBot("key",Path(d)/"db")
            try:
                c=bot.update_control=Control(Path(d)/".updates")
                c.save(initial_state("a"*40))
                bot.boot_id="test-boot"
                await bot.on_ready()
                self.assertEqual(read_json(c.ready)["boot"],"test-boot")
                c.queue("update",42,42); req=c.claim()
                c.finish(c.load(),req,True,"업데이트 완료")
                messages=[]
                class User:
                    async def send(self,message,**kw): messages.append(message)
                async def fetch(user_id):
                    self.assertEqual(user_id,42); return User()
                bot.fetch_user=fetch
                await bot.notify_update_result()
                await bot.notify_update_result()
                self.assertEqual(len(messages),1)
                self.assertIn("업데이트 완료",messages[0])
                self.assertTrue(read_json(c.ack)["delivered"])
            finally: await bot.close()

    async def test_trial_worker_blocks_commands_until_launcher_commits_release(self):
        from maplebot.update_control import Control, initial_state
        class Response:
            async def send_message(self,content,**kwargs): self.content=content
        with tempfile.TemporaryDirectory() as d:
            bot=MapleBot("key",Path(d)/"db")
            try:
                bot.update_control=Control(Path(d)/".updates")
                state=initial_state("a"*40)
                bot.update_control.save(state)
                bot.release_sha="b"*40
                interaction=SimpleNamespace(response=Response())
                self.assertFalse(await bot.tree.interaction_check(interaction))
                state["active"]="b"*40; bot.update_control.save(state)
                self.assertTrue(await bot.tree.interaction_check(interaction))
            finally: await bot.close()

    async def test_application_owner_transfer_is_rechecked_on_request(self):
        from maplebot.update_control import Control, initial_state
        class Response:
            async def send_message(self,content,**kwargs): self.content=content
            async def defer(self,**kwargs): pass
        class Followup:
            async def send(self,content,**kwargs): self.content=content
        with tempfile.TemporaryDirectory() as d:
            bot=MapleBot("key",Path(d)/"db")
            try:
                c=bot.update_control=Control(Path(d)/".updates"); c.save(initial_state("a"*40))
                bot.owner_id=42
                async def application_info(): return SimpleNamespace(team=None,owner=SimpleNamespace(id=77))
                bot.application_info=application_info
                old=SimpleNamespace(user=SimpleNamespace(id=42),response=Response(),followup=Followup())
                await bot.tree.get_command("업데이트").callback(old)
                self.assertFalse(c.request.exists())
                self.assertIn("소유자",old.followup.content)
                new=SimpleNamespace(user=SimpleNamespace(id=77),response=Response(),followup=Followup())
                await bot.tree.get_command("업데이트").callback(new)
                self.assertTrue(c.request.exists())
                self.assertIn("접수",new.followup.content)
            finally: await bot.close()


class RollbackBoardTests(unittest.IsolatedAsyncioTestCase):
    async def test_rollback_converts_saved_boards_before_queue_and_keeps_legacy_until_claim(self):
        import time
        from maplebot.update_control import Control, initial_state, read_json
        class Response:
            async def defer(self,**kwargs): pass
        class Followup:
            async def send(self,content,**kwargs): self.content=content
        with tempfile.TemporaryDirectory() as d:
            bot=MapleBot("key",Path(d)/"db")
            try:
                ch=Channel()
                async def channel_for(channel_id): return ch
                bot.channel_for=channel_for
                async def info(): return SimpleNamespace(team=None,owner=SimpleNamespace(id=42))
                bot.application_info=info
                c=bot.update_control=Control(Path(d)/".updates")
                state=initial_state("b"*40); state.update(previous="a"*40,rollback_until=time.time()+3600); c.save(state)
                now=datetime.now(KST)
                row={"title":"저장된 이벤트","date_event_start":(now-timedelta(days=1)).isoformat(),"date_event_end":(now+timedelta(days=1)).isoformat()}
                bot.store.put_snapshot("event",[row],now)
                bot.last_attempt["event"]=now
                old=await publish_board(bot.store,1,"event",ch,render("event",[row],now,now))
                interaction=SimpleNamespace(user=SimpleNamespace(id=42),response=Response(),followup=Followup())
                ch.fail_pin=True
                await bot.request_update(interaction,"rollback")
                self.assertFalse(c.request.exists())
                self.assertEqual(list(ch.messages),[old.id])
                ch.fail_pin=False
                await bot.request_update(interaction,"rollback")
                self.assertEqual(read_json(c.request)["kind"],"rollback")
                msg=ch.messages[bot.store.boards()[0][3]]
                self.assertFalse(msg.flags.components_v2)
                self.assertIn("저장된 이벤트",msg.embeds[0].description)
                await bot.refresh_boards(bot.store.boards())
                self.assertEqual(list(ch.messages),[msg.id])
                req=c.claim()
                await bot.refresh_boards(bot.store.boards())
                self.assertEqual(list(ch.messages),[msg.id])
                c.finish(c.load(),req,False,"실패")
                await bot.refresh_boards(bot.store.boards())
                new=ch.messages[bot.store.boards()[0][3]]
                self.assertTrue(new.flags.components_v2)
                await bot.retire(bot.store.boards()[0])
                self.assertFalse(new.pinned)
                self.assertIn("자동 갱신이 중지",layout_text(new))
            finally: await bot.close()


class AlertRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from unittest.mock import AsyncMock
        self.bot=MapleBot("",":memory:")
        self.addCleanup(self.bot.store.close)
        self.config=self.bot.tree.get_command("설정").callback
        self.guild=SimpleNamespace(id=1,me=None,get_channel=lambda i:self.dest if i==9 else None)
        self.perms=SimpleNamespace(view_channel=True,send_messages=True,mention_everyone=True)
        self.dest=SimpleNamespace(guild=self.guild,id=9,send=AsyncMock(),permissions_for=lambda m:self.perms)
        self.source=SimpleNamespace(guild=self.guild,id=2,send=AsyncMock())
        self.inter=SimpleNamespace(guild=self.guild,guild_id=1,response=AsyncMock(),followup=AsyncMock())

    async def test_alert_switch_route_and_baseline(self):
        from maplebot.bot import board_alert
        from maplebot.now_board import alert_settings
        async def update(value):
            await board_alert(self.bot.store,1,"event",self.source,Message(1,self.source),
                              [discord.Embed(description=value)])
        await self.config(self.inter,알림채널=self.dest)
        await update("A")
        await update("B")
        self.assertEqual(self.dest.send.await_args.kwargs["content"],"@everyone <#2> 채널이 업데이트 됏음ㅋ..")
        await self.config(self.inter,알림=False)
        await update("C")
        await self.config(self.inter,알림=True,멘션=False)
        await update("C")
        self.dest.send.assert_awaited_once()
        await update("D")
        self.assertEqual(self.dest.send.await_args.kwargs["content"],"<#2> 채널이 업데이트 됏음ㅋ..")
        self.assertFalse(self.dest.send.await_args.kwargs["allowed_mentions"].everyone)
        self.source.send.assert_not_awaited()
        self.assertEqual(alert_settings(self.bot.store,2),(True,True,None))
        await self.config(self.inter,기본채널=True)
        await update("E")
        self.source.send.assert_awaited_once()

    async def test_no_permission_or_deleted_channel(self):
        from maplebot.now_board import alert_settings, send_alert
        self.perms.mention_everyone=False
        await self.config(self.inter,알림채널=self.dest)
        self.assertIsNone(alert_settings(self.bot.store,1)[2])
        await self.config(self.inter,멘션=False,알림채널=self.dest)
        self.guild.get_channel=lambda i:None
        await send_alert(self.bot.store,1,self.source,"test")
        self.source.send.assert_not_awaited()
        self.dest.send.assert_not_awaited()

    async def test_broadcast_targets_configured_chat_once(self):
        from test_now_board import FakeChannel, payload, row
        from maplebot.now_board import publish_now
        ch=FakeChannel()
        ch.guild=self.guild
        await self.config(self.inter,알림채널=self.dest)
        for _ in range(2):
            await publish_now(self.bot.store,1,ch,payload(row("video")),NOW)
        self.dest.send.assert_awaited_once()
        self.assertEqual(self.dest.send.await_args.kwargs["content"],"@everyone <#2> 채널이 업데이트 됏음ㅋ..")
        self.assertEqual(ch.sends,1)


class ApiDiagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_nexon_status_without_secrets(self):
        from unittest.mock import MagicMock, AsyncMock
        from maplebot.sources import Sources, SourceError
        session=MagicMock()
        response=session.get.return_value.__aenter__.return_value
        response.status=429
        response.json=AsyncMock(return_value={"error":{"name":"OPENAPI0007","message":"secret"}})
        source=Sources(session,"secret",None)
        with self.assertRaisesRegex(SourceError,"^Nexon HTTP 429 OPENAPI0007$"):
            await source.nexon("notice")
        with self.assertRaisesRegex(SourceError,"재시도 대기"):
            await source.nexon("notice-event")
        session.get.assert_called_once()
        source.next_request=0
        response.json.side_effect=ValueError("secret")
        with self.assertRaisesRegex(SourceError,"^Nexon HTTP 429$"):
            await source.nexon("notice")
        with self.assertRaisesRegex(SourceError,"NEXON_API_KEY 미설정"):
            await Sources(session,None,None).nexon("notice")

    async def test_daily_budget(self):
        from maplebot.sources import Sources, SourceError
        with Store(":memory:") as store:
            source=Sources(None,"test",store)
            for _ in range(950):
                source.reserve_request()
            with self.assertRaises(SourceError):
                Sources(None,"test",store).reserve_request()
            store.db.execute("UPDATE nexon_requests SET at=0")
            source.reserve_request()

class RefreshDiagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_refresh_errors_show_safe_cause_then_clear(self):
        from unittest.mock import AsyncMock,patch
        from maplebot.sources import SourceError
        bot=MapleBot("key",":memory:")
        try:
            bot.sources=AsyncMock()
            bot.sources.fetch.side_effect=[SourceError("Nexon HTTP 429 OPENAPI00007"),ValueError("private"),[]]
            bot.channel_for=AsyncMock(return_value=SimpleNamespace(guild=SimpleNamespace(id=1)))
            rows=[(1,"event",2,3)]
            with patch("maplebot.bot.publish_board"),patch("maplebot.bot.board_alert"):
                self.assertEqual(await bot.refresh_boards(rows,True),["이벤트 (Nexon HTTP 429 OPENAPI00007)"])
                self.assertEqual(await bot.refresh_boards(rows,True),["이벤트 (ValueError)"])
                self.assertEqual(await bot.refresh_boards(rows,True),[])
        finally:
            await bot.close()

    async def test_rate_limit_retries_after_shared_cooldown(self):
        import time
        from unittest.mock import AsyncMock
        from maplebot.sources import RateLimited
        bot=MapleBot("key",":memory:")
        try:
            bot.sources=AsyncMock()
            bot.sources.delay=300
            bot.sources.next_request=time.monotonic()+300
            bot.sources.fetch.side_effect=[RateLimited("Nexon HTTP 429"),[]]
            await bot.snapshot("event",True)
            await bot.snapshot("event")
            self.assertEqual(bot.sources.fetch.await_count,1)
            bot.sources.next_request=0
            await bot.snapshot("event")
            await bot.snapshot("event")
            self.assertEqual(bot.sources.fetch.await_count,2)
            self.assertFalse(bot.failed["event"])
        finally: await bot.close()

    async def test_server_refresh_during_nexon_cooldown(self):
        from unittest.mock import AsyncMock,patch
        import time
        from maplebot.sources import Sources,MAPLESTATUS
        bot=MapleBot("key",":memory:")
        try:
            channel=Channel()
            for kind in ("event","server"):
                m=await channel.send(view=None)
                bot.store.put_board(1,kind,2,m.id)
            bot.channel_for=AsyncMock(return_value=channel)
            bot.sources=Sources(None,"key",bot.store)
            bot.sources.delay=300
            bot.sources.next_request=time.monotonic()+300
            bot.sources._json=AsyncMock(return_value=[{"info":{"_id":"login"},"data":[
                {"name":"Login","status":1,"last_updated":datetime.now(KST).isoformat(),
                 "latency":{"now":{"rating":"normal","value":135}}}]}])
            with patch("maplebot.cards.png",return_value=b"png") as png:
                errors=await bot.refresh_boards(bot.store.boards(),force=True)
                self.assertEqual(len(errors),1)
                self.assertIn("넥슨 호출량 초과",errors[0])
                bot.sources._json.assert_awaited_once_with(MAPLESTATUS,None,None)
                self.assertEqual(channel.messages[2].edits,1)
                self.assertIn("135",png.call_args.args[1])
                self.assertIn("attachment://server.png",layout_text(channel.messages[2]))
        finally: await bot.close()
