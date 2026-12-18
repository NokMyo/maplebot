import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import discord
from maplebot.bot import MapleBot
from test_bot import Channel, layout_text

class NowIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.bot=MapleBot(None,Path(self.directory.name)/"db")
        self.channel=Channel()
        self.guild=SimpleNamespace(id=1,me=object())
        self.channel.guild=self.guild
        self.channel.permissions_for=lambda member: discord.Permissions(view_channel=True,send_messages=True,embed_links=True,read_message_history=True,mention_everyone=True)
        self.bot.channel_for=AsyncMock(return_value=self.channel)
        self.bot.sources=SimpleNamespace(fetch=AsyncMock(return_value={"history":[],"current":None}))
    async def asyncTearDown(self):
        await self.bot.close()
        self.directory.cleanup()
    def interaction(self):
        return SimpleNamespace(guild=self.guild,guild_id=1,response=SimpleNamespace(defer=AsyncMock(),send_message=AsyncMock()),followup=SimpleNamespace(send=AsyncMock()))
    async def test_now_choice_is_installable_without_nexon_key(self):
        choice=discord.app_commands.Choice(name="메이플 NOW",value="now")
        cmd=self.bot.tree.get_command("설치")
        self.assertIn("now",[c.value for c in cmd.parameters[0].choices])
        i=self.interaction()
        await cmd.callback(i,choice,self.channel)
        self.assertIn("설치 완료",i.followup.send.call_args.args[0])
        self.assertEqual(self.bot.store.boards(),[])
        self.assertIn("예정된 방송 없음",layout_text(list(self.channel.messages.values())[-1]))
    async def test_now_rejects_channel_used_by_another_dashboard(self):
        self.bot.store.put_board(1,"event",2,99)
        i=self.interaction()
        await self.bot.tree.get_command("설치").callback(i,discord.app_commands.Choice(name="메이플 NOW",value="now"),self.channel)
        self.assertIn("전용 채널",i.followup.send.call_args.args[0])
        self.assertEqual(self.channel.sends,0)

    async def test_refresh_failure_preserves_snapshot_and_does_not_say_no_schedule(self):
        await self.bot.snapshot_now(force=True)
        self.bot.sources.fetch.side_effect=RuntimeError("network")
        payload,failed=await self.bot.snapshot_now(force=True)
        self.assertTrue(failed)
        self.assertEqual(payload,{"history":[],"current":None})
    async def test_invalid_source_does_not_poison_last_good_snapshot(self):
        await self.bot.snapshot_now(force=True)
        self.bot.sources.fetch.return_value={"history":[{"title":"invalid"}],"current":None}
        payload,failed=await self.bot.snapshot_now(force=True)
        self.assertTrue(failed)
        self.assertEqual(payload,{"history":[],"current":None})

    async def test_deleted_now_channel_does_not_block_remove_or_rollback(self):
        from maplebot.now_board import now_config
        choice=discord.app_commands.Choice(name="메이플 NOW",value="now")
        await self.bot.tree.get_command("설치").callback(self.interaction(),choice,self.channel)
        self.bot.channel_for.side_effect=discord.NotFound(SimpleNamespace(status=404,reason="Not Found"),"deleted")
        await self.bot.prepare_legacy_boards()
        i=self.interaction()
        await self.bot.tree.get_command("제거").callback(i,choice)
        self.assertIsNone(now_config(self.bot.store,1))
        self.assertIn("중지",i.followup.send.call_args.args[0])

    async def test_refresh_installed_now_and_pause_without_legacy_board_migration(self):
        i=self.interaction()
        choice=discord.app_commands.Choice(name="메이플 NOW",value="now")
        await self.bot.tree.get_command("설치").callback(i,choice,self.channel)
        with patch("maplebot.bot.pause_now",new_callable=AsyncMock) as pause:
            await self.bot.prepare_legacy_boards()
            pause.assert_awaited_once()
        self.assertEqual(self.bot.store.boards(),[])
