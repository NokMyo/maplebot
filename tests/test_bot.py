import tempfile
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
    def __init__(self,i): self.id=i; self.pinned=False; self.edits=0
    async def edit(self,**kw): self.edits+=1; self.embeds=kw.get("embeds",[])
    async def pin(self,**kw): self.pinned=True
    async def unpin(self,**kw): self.pinned=False
class Channel:
    id=2
    def __init__(self): self.messages={}; self.sends=0
    async def send(self,**kw):
        self.sends+=1
        m=Message(self.sends); m.embeds=kw.get("embeds",[]); m.jump_url="https://discord.com/channels/1/2/3"; self.messages[m.id]=m; return m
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

class InstallTests(unittest.IsolatedAsyncioTestCase):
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
                self.assertIn("최신 이벤트",message.embeds[0].description)
                self.assertNotIn("이전 이벤트",message.embeds[0].description)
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
