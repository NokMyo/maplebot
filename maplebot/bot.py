"""Fixed-message Discord dashboards with per-guild configuration."""
import asyncio
import logging
import os
from datetime import datetime
from pathlib import Path
import aiohttp
import discord
from discord import app_commands
from discord.ext import tasks
from .core import TITLES, INTERVALS, KST, Store
from .boards import render
from .sources import Sources

log=logging.getLogger("maplebot")
KINDS=[app_commands.Choice(name=v,value=k) for k,v in TITLES.items()]
MENTIONS=discord.AllowedMentions.none()

async def publish_board(store,guild,kind,channel,embeds):
    """Edit the saved message; recreate only if it no longer exists."""
    old=next((r for r in store.boards() if r[:2]==(guild,kind)),None)
    message=None
    if old and old[2]==channel.id:
        try: message=await channel.fetch_message(old[3])
        except discord.NotFound: pass
    if message is None:
        message=await channel.send(embeds=embeds,allowed_mentions=MENTIONS)
        store.put_board(guild,kind,channel.id,message.id)
    else:
        await message.edit(embeds=embeds,allowed_mentions=MENTIONS)
    if not message.pinned:
        # Pin permission can be removed later; retain the same message either way.
        try: await message.pin(reason="도빵선생 디스코드 앱 고정 상황판")
        except discord.Forbidden: log.warning("Cannot pin board %s",message.id)
    return message

class MapleBot(discord.Client):
    def __init__(self,key,path):
        super().__init__(intents=discord.Intents.default(),allowed_mentions=MENTIONS)
        self.tree=app_commands.CommandTree(self)
        self.store=Store(path)
        self.key=key
        self.lock=asyncio.Lock()
        self.last_attempt={}
        self.failed={}
        self.install_commands()
    async def setup_hook(self):
        self.http_session=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20),trust_env=True,
                                                headers={"User-Agent":"Maplebot/1.1 (Discord dashboard)"})
        self.sources=Sources(self.http_session,self.key,self.store)
        await self.tree.sync()
        self.refresh_loop.start()
    async def close(self):
        self.refresh_loop.cancel()
        if hasattr(self,"http_session"): await self.http_session.close()
        self.store.close()
        await super().close()
    async def channel_for(self,channel_id):
        ch=self.get_channel(channel_id) or await self.fetch_channel(channel_id)
        if not isinstance(ch,discord.TextChannel): raise ValueError("텍스트 채널이 아닙니다.")
        return ch
    async def snapshot(self,kind,force=False):
        now=datetime.now(KST)
        last=self.last_attempt.get(kind)
        if force or not last or (now-last).total_seconds()>=INTERVALS[kind]:
            self.last_attempt[kind]=now
            try:
                payload=await self.sources.fetch(kind,force=force)
                # Validate and render before persisting: malformed responses cannot poison the cache.
                render(kind,payload,now,now)
                self.store.put_snapshot(kind,payload,now)
                self.failed[kind]=False
            except Exception as exc:
                self.failed[kind]=True
                log.warning("%s refresh failed: %s",kind,type(exc).__name__)
        saved=self.store.get_snapshot(kind)
        return render(kind,saved[0] if saved else None,saved[1] if saved else None,
                      datetime.now(KST),self.failed.get(kind,False))
    async def refresh_boards(self,rows,force=False):
        problems=[]
        for kind in dict.fromkeys(r[1] for r in rows):
            embeds=await self.snapshot(kind,force)
            for guild,k,channel_id,_ in rows:
                if k!=kind: continue
                try:
                    channel=await self.channel_for(channel_id)
                    if channel.guild.id!=guild: raise ValueError("길드 불일치")
                    await publish_board(self.store,guild,k,channel,embeds)
                except Exception as exc:
                    log.warning("Board %s/%s: %s",guild,k,type(exc).__name__)
                    problems.append(TITLES[k])
            if self.failed.get(kind): problems.append(TITLES[kind])
        return sorted(set(problems))
    @tasks.loop(seconds=60)
    async def refresh_loop(self):
        async with self.lock:
            try: await self.refresh_boards(self.store.boards())
            except Exception: log.exception("Dashboard refresh loop")
    @refresh_loop.before_loop
    async def before_refresh(self): await self.wait_until_ready()

    def install_commands(self):
        @self.tree.command(name="설치",description="선택한 정보 상황판을 채널에 설치합니다.")
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.choices(종류=KINDS)
        async def install(interaction:discord.Interaction,종류:app_commands.Choice[str],채널:discord.TextChannel):
            await interaction.response.defer(ephemeral=True)
            guild=interaction.guild
            if guild is None or 채널.guild.id!=guild.id:
                await interaction.followup.send("같은 서버의 채널을 선택해 주세요.",ephemeral=True); return
            if 종류.value!="server" and not self.key:
                await interaction.followup.send("운영자가 NEXON_API_KEY를 설정해야 사용할 수 있습니다.",ephemeral=True); return
            perms=채널.permissions_for(guild.me)
            if not all((perms.view_channel,perms.send_messages,perms.embed_links,perms.read_message_history)):
                await interaction.followup.send("봇에 채널 보기, 메시지 보내기, 링크 첨부, 메시지 기록 읽기 권한이 필요합니다.",ephemeral=True); return
            async with self.lock:
                old=next((r for r in self.store.boards() if r[:2]==(guild.id,종류.value)),None)
                embeds=await self.snapshot(종류.value,force=True)
                message=await publish_board(self.store,guild.id,종류.value,채널,embeds)
                if old and old[2]!=채널.id:
                    await self.retire(old)
                note=" (메시지 고정 권한 확인 필요)" if not message.pinned else ""
                status="정보 조회 실패 · 자동 갱신 시 재시도" if self.failed.get(종류.value) else "최신 조회 정보 표시"
                await interaction.followup.send(f"{종류.name} 설치 완료 · {status}\n{message.jump_url}{note}",ephemeral=True)
        @self.tree.command(name="제거",description="선택한 상황판 자동 갱신을 중지합니다.")
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.choices(종류=KINDS)
        async def remove(interaction:discord.Interaction,종류:app_commands.Choice[str]):
            await interaction.response.defer(ephemeral=True)
            async with self.lock:
                old=next((r for r in self.store.boards() if r[:2]==(interaction.guild_id,종류.value)),None)
                self.store.remove_board(interaction.guild_id,종류.value)
                if old: await self.retire(old)
            await interaction.followup.send("자동 갱신을 중지했습니다. 이전 메시지는 남겨 둡니다.",ephemeral=True)
        @self.tree.command(name="새로고침",description="현재 서버에 설치된 상황판을 다시 갱신합니다.")
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.checks.cooldown(1,60,key=lambda i:i.guild_id)
        async def refresh(interaction:discord.Interaction):
            await interaction.response.defer(ephemeral=True)
            async with self.lock:
                rows=[r for r in self.store.boards() if r[0]==interaction.guild_id]
                errors=await self.refresh_boards(rows,force=True)
            msg=("갱신 실패 또는 이전 데이터 표시: "+", ".join(errors)) if errors else ("갱신 완료" if rows else "설치된 상황판이 없습니다.")
            await interaction.followup.send(msg,ephemeral=True)
        @self.tree.command(name="설정",description="현재 서버의 상황판 설치 현황을 확인합니다.")
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        async def config(interaction:discord.Interaction):
            rows=[r for r in self.store.boards() if r[0]==interaction.guild_id]
            await interaction.response.send_message("\n".join(f"{TITLES[k]}: <#{c}>" for _,k,c,_ in rows) or "설치된 상황판 없음",ephemeral=True)
        @self.tree.error
        async def command_error(interaction:discord.Interaction,error:app_commands.AppCommandError):
            log.warning("Command error: %s",type(error).__name__)
            msg="서버 관리 권한을 확인하거나 잠시 후 다시 시도해 주세요."
            if interaction.response.is_done(): await interaction.followup.send(msg,ephemeral=True)
            else: await interaction.response.send_message(msg,ephemeral=True)
    async def retire(self,row):
        try:
            channel=await self.channel_for(row[2])
            message=await channel.fetch_message(row[3])
            if message.pinned: await message.unpin(reason="도빵선생 디스코드 앱 상황판 설치 해제")
            await message.edit(content="자동 갱신이 중지된 상황판입니다.",embeds=[])
        except (discord.HTTPException,ValueError): log.warning("Could not retire previous dashboard")

def main():
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(name)s %(message)s")
    token=os.environ.get("DISCORD_TOKEN")
    if not token: raise SystemExit("DISCORD_TOKEN 환경변수를 설정해 주세요.")
    path=Path(os.environ.get("MAPLEBOT_DB","data/maplebot.db"))
    path.parent.mkdir(parents=True,exist_ok=True)
    MapleBot(os.environ.get("NEXON_API_KEY"),path).run(token)

if __name__=="__main__": main()
