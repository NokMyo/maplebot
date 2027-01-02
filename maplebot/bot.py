"""Fixed-message Discord dashboards with per-guild configuration."""
import asyncio
import json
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
from .core import remember_extensions
from .cards import publish as publish_card
from .components import build_layout, retired_layout
from .sources import Sources, SourceError, RateLimited
from .now_board import publish_now, now_configs, now_config, remove_now, pause_now, now_layout, alert_settings, send_alert
from .update_control import (Control, GitRelease, UpdateError, is_owner, rollback_target,
                             read_json, write_json)
import time

log=logging.getLogger("maplebot")
NOW_TITLE="메이플 NOW"
KINDS=[app_commands.Choice(name=v,value=k) for k,v in TITLES.items()]+[app_commands.Choice(name=NOW_TITLE,value="now")]
MENTIONS=discord.AllowedMentions.none()

async def retire_message(message,delete=False):
    """Retire a superseded board without trying to remove the V2 flag."""
    if message.pinned:
        await message.unpin(reason="도빵선생 디스코드 앱 상황판 설치 해제")
    if delete:
        try:
            await message.delete()
            return
        except discord.NotFound:
            return
        except discord.HTTPException:
            log.warning("Could not delete superseded board %s",message.id)
    if message.flags.components_v2:
        await message.edit(view=retired_layout(),allowed_mentions=MENTIONS)
    else:
        await message.edit(content="자동 갱신이 중지된 상황판입니다.",embeds=[],allowed_mentions=MENTIONS)

async def publish_board(store,guild,kind,channel,embeds,*,components=True):
    """Edit in place unless the current message has the wrong irreversible format."""
    old=next((r for r in store.boards() if r[:2]==(guild,kind)),None)
    message=None
    if old and old[2]==channel.id:
        try: message=await channel.fetch_message(old[3])
        except discord.NotFound: pass
    payload={"view":build_layout(kind,embeds)} if components else {"embeds":embeds}
    async def deliver(target,edit=False):
        if components and kind in {"server","sunday","maintenance"}:
            return await publish_card(kind,target,edit,embeds[0],payload["view"],MENTIONS)
        method=target.edit if edit else target.send
        return await method(**payload,allowed_mentions=MENTIONS)
    replacing=message is not None and message.flags.components_v2!=components
    if replacing:
        previous=message
        message=await deliver(channel)
        # Keep the previous board authoritative until replacement is pinned and committed.
        was_pinned=previous.pinned
        try:
            try:
                await message.pin(reason="도빵선생 디스코드 앱 고정 상황판")
            except discord.Forbidden:
                if was_pinned: raise
                log.warning("Cannot pin board %s",message.id)
            if was_pinned:
                await previous.unpin(reason="도빵선생 디스코드 앱 메시지 형식 전환")
            store.put_board(guild,kind,channel.id,message.id)
        except (Exception, asyncio.CancelledError):
            try:
                await message.delete()
            except discord.HTTPException:
                log.warning("Could not clean up failed replacement %s",message.id)
            if was_pinned and not previous.pinned:
                try: await previous.pin(reason="상황판 형식 전환 취소")
                except discord.HTTPException: log.warning("Could not restore previous pin")
            raise
        try: await retire_message(previous,delete=True)
        except discord.HTTPException: log.warning("Could not retire superseded board %s",previous.id)
        return message
    if message is None:
        message=await deliver(channel)
        store.put_board(guild,kind,channel.id,message.id)
    else:
        await deliver(message,True)
    if not message.pinned:
        try: await message.pin(reason="도빵선생 디스코드 앱 고정 상황판")
        except discord.Forbidden: log.warning("Cannot pin board %s",message.id)
    return message

async def board_alert(store,guild,kind,channel,message,embeds):
    if kind not in {"event","sunday","maintenance"}:
        return
    card=embeds[0]
    description=card.description or ""
    sunday_ready=kind=="sunday" and description.startswith("**◆ ")
    if sunday_ready:
        description=description.partition("\n")[2]  # Ignore elapsed weeks.
    data=[description,card.url,card.image.url]
    if kind=="maintenance":
        # Relative countdowns and progress change on every poll.
        data.extend((f.name,f.value) for f in card.fields
                    if f.name in {"시작 시간","예정 종료","추가 점검 공지"})
    value=json.dumps(data,ensure_ascii=False)
    with store.db:
        store.db.execute("""CREATE TABLE IF NOT EXISTS board_mentions(
            guild INTEGER,kind TEXT,message INTEGER,value TEXT,PRIMARY KEY(guild,kind))""")
        old=store.db.execute("SELECT message,value FROM board_mentions WHERE guild=? AND kind=?",
                             (guild,kind)).fetchone()
        if old and old[0]==message.id and old[1]==value:
            return
        store.db.execute("INSERT OR REPLACE INTO board_mentions VALUES(?,?,?,?)",
                         (guild,kind,message.id,value))
    if old and old[0]==message.id and (kind!="sunday" or sunday_ready):
        await send_alert(store,guild,channel,f"{TITLES[kind]} 상황판이 변경됐어요. <{message.jump_url}>")


class MapleBot(discord.Client):
    def __init__(self,key,path):
        super().__init__(intents=discord.Intents.default(),allowed_mentions=MENTIONS)
        self.tree=app_commands.CommandTree(self)
        self.store=Store(path)
        self.key=key
        self.lock=asyncio.Lock()
        self.last_attempt={}
        self.failed={}
        self.refresh_errors={}
        self.rate_limited=set()
        update_root=os.environ.get("MAPLEBOT_UPDATE_ROOT")
        self.boot_id=os.environ.get("MAPLEBOT_BOOT_ID")
        self.release_sha=os.environ.get("MAPLEBOT_RELEASE_SHA")
        self.update_control=Control(Path(update_root)) if update_root and self.boot_id else None
        self.owner_id=None
        self.tree.interaction_check=self.command_gate
        self.install_commands()
    async def setup_hook(self):
        self.http_session=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20),trust_env=True,
                                                headers={"User-Agent":"Maplebot/1.1 (Discord dashboard)"})
        self.sources=Sources(self.http_session,self.key,self.store)
        if self.update_control:
            await self.refresh_owner()
        await self.tree.sync()
        self.refresh_loop.start()
        if self.update_control: self.update_report_loop.start()
    async def close(self):
        self.refresh_loop.cancel()
        self.update_report_loop.cancel()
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
        due=not last or (now-last).total_seconds()>=INTERVALS[kind]
        if kind in self.rate_limited:
            due=time.monotonic()>=self.sources.next_request or not self.sources.delay
        if force or due:
            self.rate_limited.discard(kind)
            self.last_attempt[kind]=now
            try:
                payload=await self.sources.fetch(kind,force=force)
                if kind=="maintenance":
                    previous=self.store.get_snapshot(kind)
                    remember_extensions(payload,previous[0] if previous else [],now)
                # Validate and render before persisting: malformed responses cannot poison the cache.
                # Validate the largest (failure-warning) V2 payload too.
                build_layout(kind,render(kind,payload,now,now,failed=True))
                self.store.put_snapshot(kind,payload,now)
                self.failed[kind]=False
                self.refresh_errors.pop(kind,None)
            except Exception as exc:
                if isinstance(exc,RateLimited):
                    self.rate_limited.add(kind)
                self.failed[kind]=True
                # Only SourceError carries sanitized, public diagnostics.
                self.refresh_errors[kind]=str(exc) if isinstance(exc,SourceError) else type(exc).__name__
                log.warning("%s refresh failed: %s",kind,exc if isinstance(exc,SourceError) else type(exc).__name__)
        saved=self.store.get_snapshot(kind)
        return render(kind,saved[0] if saved else None,saved[1] if saved else None,
                      datetime.now(KST),self.failed.get(kind,False))
    async def snapshot_now(self,force=False):
        now=datetime.now(KST)
        last=self.last_attempt.get("now")
        if force or last is None or (now-last).total_seconds()>=60:
            self.last_attempt["now"]=now
            try:
                payload=await self.sources.fetch("now",force=force)
                if not isinstance(payload,dict) or not isinstance(payload.get("history"),list) or "current" not in payload:
                    raise ValueError("Maple NOW response")
                current=payload["current"]
                for row in payload["history"]+([current] if current is not None else []):
                    if not isinstance(row,dict) or not isinstance(row.get("id"),str) or not row["id"] or row.get("status") not in {"scheduled","live","ended"}:
                        raise ValueError("Invalid Maple NOW row")
                    now_layout(row,now,latest=row is current).to_components()
                self.store.put_snapshot("now",payload,now)
                self.failed["now"]=False
            except Exception as exc:
                self.failed["now"]=True
                log.warning("Maple NOW refresh failed: %s",type(exc).__name__)
        saved=self.store.get_snapshot("now")
        return (saved[0] if saved else None,self.failed.get("now",not saved))

    async def refresh_now(self,guild_id=None,force=False):
        rows=[r for r in now_configs(self.store) if guild_id is None or r[0]==guild_id]
        if not rows or self.rollback_pending(): return []
        payload,failed=await self.snapshot_now(force)
        problems=failed
        for guild,channel_id,_ in rows:
            try:
                channel=await self.channel_for(channel_id)
                if channel.guild.id!=guild: raise ValueError("길드 불일치")
                await publish_now(self.store,guild,channel,payload,datetime.now(KST),failed=failed)
            except Exception as exc:
                log.warning("Maple NOW board %s: %s",guild,type(exc).__name__)
                problems=True
        return [NOW_TITLE] if problems else []

    async def refresh_boards(self,rows,force=False):
        problems=[]
        for kind in sorted(dict.fromkeys(r[1] for r in rows),key=lambda k:k!="server"):
            embeds=await self.snapshot(kind,force)
            for guild,k,channel_id,_ in rows:
                if k!=kind: continue
                try:
                    channel=await self.channel_for(channel_id)
                    if channel.guild.id!=guild: raise ValueError("길드 불일치")
                    message=await publish_board(self.store,guild,k,channel,embeds,components=not self.rollback_pending())
                    if not self.failed.get(k) and not self.rollback_pending():
                        await board_alert(self.store,guild,k,channel,message,embeds)
                except Exception as exc:
                    log.warning("Board %s/%s: %s",guild,k,type(exc).__name__)
                    reason="Discord 권한 부족" if isinstance(exc,discord.Forbidden) else type(exc).__name__
                    problems.append(f"{TITLES[k]} (게시 실패 · {reason})")
            if self.failed.get(kind):
                reason=self.refresh_errors.get(kind,"조회 실패")
                if kind in self.rate_limited:
                    wait=max(0,int(self.sources.next_request-time.monotonic())+1)
                    reason=f"넥슨 호출량 초과 · {wait}초 후부터 자동 재시도"
                problems.append(f"{TITLES[kind]} ({reason})")
        return sorted(set(problems))
    @tasks.loop(seconds=60)
    async def refresh_loop(self):
        async with self.lock:
            try:
                await self.refresh_boards(self.store.boards())
                await self.refresh_now()
            except Exception: log.exception("Dashboard refresh loop")
    @refresh_loop.before_loop
    async def before_refresh(self): await self.wait_active()

    def active_release(self):
        if not self.update_control or not self.release_sha: return True
        try: return self.update_control.load()["active"]==self.release_sha
        except (UpdateError,OSError,ValueError): return False

    async def wait_active(self):
        await self.wait_until_ready()
        while not self.active_release(): await asyncio.sleep(0.25)

    async def command_gate(self,interaction):
        if self.active_release(): return True
        await interaction.response.send_message("새 실행 버전 검증 중입니다. 잠시 후 다시 시도하세요.",ephemeral=True)
        return False

    async def on_ready(self):
        if self.update_control and self.boot_id:
            write_json(self.update_control.ready,{"boot":self.boot_id})
        log.info("도빵선생 디스코드 앱 준비 완료")

    async def on_disconnect(self):
        if self.update_control and self.boot_id:
            ready=read_json(self.update_control.ready)
            if ready and ready.get("boot")==self.boot_id:
                self.update_control.ready.unlink(missing_ok=True)

    async def refresh_owner(self):
        try:
            info=await asyncio.wait_for(self.application_info(),timeout=10)
            self.owner_id=info.team.owner_id if info.team else info.owner.id
        except (discord.HTTPException,TimeoutError):
            self.owner_id=None
            log.warning("Application owner lookup failed; update authorization denied.")
        return self.owner_id

    def rollback_pending(self):
        if not self.update_control: return False
        with self.update_control.locked():
            state=self.update_control.load()
            request=read_json(self.update_control.request) or {}
            return any(r.get("kind")=="rollback" for r in (state.get("pending") or {},request))

    async def prepare_legacy_boards(self):
        """Convert all installed V2 messages before handing control to old code."""
        for guild,kind,channel_id,message_id in self.store.boards():
            channel=await self.channel_for(channel_id)
            if channel.guild.id!=guild: raise ValueError("길드 불일치")
            try: message=await channel.fetch_message(message_id)
            except discord.NotFound: continue
            if not message.flags.components_v2: continue
            saved=self.store.get_snapshot(kind)
            embeds=render(kind,saved[0] if saved else None,saved[1] if saved else None,
                          datetime.now(KST),self.failed.get(kind,not saved))
            await publish_board(self.store,guild,kind,channel,embeds,components=False)

        for guild,channel_id,_ in now_configs(self.store):
            # Older releases never read this independent configuration. A
            # removed/inaccessible channel must not block their restoration.
            try:
                channel=await self.channel_for(channel_id)
                if channel.guild.id==guild: await pause_now(self.store,guild,channel)
            except (discord.HTTPException,ValueError):
                log.warning("Could not pause Maple NOW board %s before rollback",guild)

    async def request_update(self,interaction,kind):
        if not self.update_control:
            await interaction.response.send_message("자체 업데이트를 사용하려면 운영 서버에서 launcher.py로 시작해야 합니다.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        owner=await self.refresh_owner()
        if not is_owner(interaction.user.id,owner):
            message="봇 소유자만 실행할 수 있습니다. 소유자 조회 실패 시에도 실행하지 않습니다."
        else:
            try:
                async with self.lock:
                    if kind=="rollback":
                        with self.update_control.locked():
                            state=self.update_control.load()
                            if state.get("pending") or self.update_control.request.exists():
                                raise UpdateError("이미 업데이트 또는 복구가 진행 중입니다.")
                            rollback_target(state,time.time())
                        try:
                            await self.prepare_legacy_boards()
                        except Exception as exc:
                            log.warning("Rollback dashboard migration failed: %s",type(exc).__name__)
                            raise UpdateError("상황판 복원 실패 · 채널 및 메시지 고정 권한 확인 후 다시 시도하세요.") from None
                    self.update_control.queue(kind,interaction.user.id,owner)
                action="업데이트" if kind=="update" else "롤백"
                message=f"{action} 요청 접수 · 정상 검증 후 재시작합니다. 결과는 DM 또는 /버전에서 확인하세요."
            except UpdateError as exc:
                message=str(exc)
        await interaction.followup.send(message,ephemeral=True)

    async def version_status(self,interaction):
        version_file=Path(__file__).resolve().parent.parent/"VERSION"
        version=version_file.read_text().strip() if version_file.exists() else "미확인"
        lines=[f"**도빵선생 디스코드 앱 v{version}**"]
        active=os.environ.get("MAPLEBOT_RELEASE_SHA")
        if active: lines.append(f"현재 커밋: `{active[:7]}`")
        if not self.update_control:
            lines.append("자체 업데이트: 런처 실행 필요")
            await interaction.response.send_message("\n".join(lines),ephemeral=True)
            return
        if not is_owner(interaction.user.id,self.owner_id):
            await interaction.response.send_message("\n".join(lines),ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            state=self.update_control.load()
            repo=GitRelease(self.update_control.directory.parent)
            busy=bool(state.get("pending") or self.update_control.request.exists())
            if busy:
                lines.append("업데이트/복구 처리 중")
            else:
                try:
                    latest=await asyncio.to_thread(repo.latest)
                    latest_version=await asyncio.to_thread(repo.version,latest)
                    current=active or state["active"]
                    lines.append(f"최신 버전: v{latest_version} (`{latest[:7]}`) · "+("최신 상태" if latest==current else "업데이트 가능"))
                except UpdateError:
                    lines.append("최신 버전 조회 실패 · GitHub 접근 권한 확인")
            try:
                previous=rollback_target(state,time.time())
                previous_version=await asyncio.to_thread(repo.version,previous)
                lines.append(f"복구 가능 버전: v{previous_version} · <t:{int(state['rollback_until'])}:R>까지")
            except UpdateError:
                lines.append("복구 가능한 이전 버전 없음")
            if state.get("result"):
                lines.append(f"최근 작업: {state['result']['message']}")
        except UpdateError as exc:
            lines.append(str(exc))
        await interaction.followup.send("\n".join(lines),ephemeral=True)

    async def notify_update_result(self):
        if not self.update_control: return
        result=self.update_control.load().get("result")
        if not result or (read_json(self.update_control.ack) or {}).get("id")==result["id"]:
            return
        delivered=False
        try:
            user=await self.fetch_user(result["user"])
            await user.send("**도빵선생 디스코드 앱**\n"+result["message"],allowed_mentions=MENTIONS)
            delivered=True
        except discord.HTTPException:
            log.warning("Update result DM unavailable; use /버전.")
        write_json(self.update_control.ack,{"id":result["id"],"delivered":delivered})

    @tasks.loop(seconds=5)
    async def update_report_loop(self):
        try: await self.notify_update_result()
        except (UpdateError,OSError,ValueError):
            log.warning("Update result could not be read.")
    @update_report_loop.before_loop
    async def before_update_report(self): await self.wait_active()

    def install_commands(self):
        @self.tree.command(name="버전",description="현재 앱 버전과 소유자의 업데이트 상태를 확인합니다.")
        async def version(interaction:discord.Interaction):
            await self.version_status(interaction)
        @self.tree.command(name="업데이트",description="앱을 GitHub 최신 코드로 업데이트합니다. 소유자 전용입니다.")
        async def update(interaction:discord.Interaction):
            await self.request_update(interaction,"update")
        @self.tree.command(name="롤백",description="최근 업데이트 24시간 이내에 이전 버전으로 복구합니다. 소유자 전용입니다.")
        async def rollback(interaction:discord.Interaction):
            await self.request_update(interaction,"rollback")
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
            if 종류.value not in {"server","now","maintenance"} and not self.key:
                await interaction.followup.send("운영자가 NEXON_API_KEY를 설정해야 사용할 수 있습니다.",ephemeral=True); return
            perms=채널.permissions_for(guild.me)
            if not all((perms.view_channel,perms.send_messages,perms.embed_links,perms.read_message_history)):
                await interaction.followup.send("봇에 채널 보기, 메시지 보내기, 링크 첨부, 메시지 기록 읽기 권한이 필요합니다.",ephemeral=True); return
            if 종류.value=="now":
                enabled,mention,target=alert_settings(self.store,guild.id)
                if enabled and mention and target is None and not perms.mention_everyone:
                    await interaction.followup.send("메이플 NOW 알림을 위해 @everyone 멘션 권한이 필요합니다.",ephemeral=True); return
                async with self.lock:
                    if any(r[0]==guild.id and r[2]==채널.id for r in self.store.boards()):
                        await interaction.followup.send("메이플 NOW 전용 채널을 선택해 주세요. 다른 상황판이 이미 설치되어 있습니다.",ephemeral=True); return
                    if self.rollback_pending():
                        await interaction.followup.send("롤백 진행 중입니다.",ephemeral=True); return
                    old=now_config(self.store,guild.id)
                    payload,failed=await self.snapshot_now(force=True)
                    message=await publish_now(self.store,guild.id,채널,payload,datetime.now(KST),failed=failed)
                    if old and old[1]!=채널.id:
                        try:
                            previous=await self.channel_for(old[1])
                            if previous.guild.id==guild.id: await pause_now(self.store,guild.id,previous,message_id=old[2])
                        except (discord.HTTPException,ValueError):
                            log.warning("Could not retire previous Maple NOW board")
                    status="정보 조회 실패 · 자동 갱신 시 재시도" if failed else "최신 조회 정보 표시"
                    await interaction.followup.send(f"{NOW_TITLE} 설치 완료 · {status}\n{message.jump_url}",ephemeral=True)
                return
            async with self.lock:
                now_row=now_config(self.store,guild.id)
                if now_row and now_row[1]==채널.id:
                    await interaction.followup.send("메이플 NOW 전용 채널에는 다른 상황판을 설치할 수 없습니다.",ephemeral=True); return
                old=next((r for r in self.store.boards() if r[:2]==(guild.id,종류.value)),None)
                embeds=await self.snapshot(종류.value,force=True)
                message=await publish_board(self.store,guild.id,종류.value,채널,embeds,components=not self.rollback_pending())
                if old and old[2]!=채널.id:
                    await self.retire(old)
                note=" (메시지 고정 권한 확인 필요)" if not message.pinned else ""
                if not self.failed.get(종류.value):
                    await board_alert(self.store,guild.id,종류.value,채널,message,embeds)
                status="정보 조회 실패 · 자동 갱신 시 재시도" if self.failed.get(종류.value) else "최신 조회 정보 표시"
                await interaction.followup.send(f"{종류.name} 설치 완료 · {status}\n{message.jump_url}{note}",ephemeral=True)
        @self.tree.command(name="제거",description="선택한 상황판 자동 갱신을 중지합니다.")
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.choices(종류=KINDS)
        async def remove(interaction:discord.Interaction,종류:app_commands.Choice[str]):
            await interaction.response.defer(ephemeral=True)
            if 종류.value=="now":
                async with self.lock:
                    old=now_config(self.store,interaction.guild_id)
                    if old:
                        remove_now(self.store,interaction.guild_id)
                        try:
                            channel=await self.channel_for(old[1])
                            if channel.guild.id==interaction.guild_id:
                                await pause_now(self.store,interaction.guild_id,channel,message_id=old[2])
                        except (discord.HTTPException,ValueError):
                            log.warning("Could not pause removed Maple NOW board")
                await interaction.followup.send("자동 갱신을 중지했습니다. 지난 방송은 남겨 둡니다.",ephemeral=True)
                return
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
                server_result=""
                if any(r[1]=="server" for r in rows) and not any(err.startswith(TITLES["server"]) for err in errors):
                    saved=self.store.get_snapshot("server")
                    if saved:
                        payload,checked=saved
                        field=render("server",payload,checked,checked)[0].fields[0]
                        server_result=f"로그인 서버 조회 완료 · {checked.astimezone(KST):%H:%M:%S} KST · {field.value}"
                errors.extend(await self.refresh_now(interaction.guild_id,force=True))
            msg=("갱신 실패 또는 이전 데이터 표시\n• "+"\n• ".join(errors)) if errors else ("갱신 완료" if rows or now_config(self.store,interaction.guild_id) else "설치된 상황판이 없습니다.")
            if server_result: msg=server_result+("\n"+msg if errors else "\n전체 갱신 완료")
            await interaction.followup.send(msg,ephemeral=True)
        @self.tree.command(name="설정",description="상황판을 확인하고 서버 전체의 변경 알림을 설정합니다.")
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.checks.has_permissions(manage_guild=True)
        @app_commands.describe(알림="상황판 변경 알림 켜기 또는 끄기",멘션="@everyone 사용 여부",
                               알림채널="변경 알림을 모아서 받을 채널",기본채널="각 상황판 채널에서 알림 받기로 복원")
        async def config(interaction:discord.Interaction,알림:bool=None,멘션:bool=None,
                         알림채널:discord.TextChannel=None,기본채널:bool=False):
            await interaction.response.defer(ephemeral=True)
            guild=interaction.guild
            async with self.lock:
                enabled,mention,target=alert_settings(self.store,guild.id)
                if 알림채널 is not None and (기본채널 or 알림채널.guild.id!=guild.id):
                    await interaction.followup.send("같은 서버의 알림채널 또는 기본채널 중 하나만 선택해 주세요.",ephemeral=True)
                    return
                if 알림 is not None: enabled=알림
                if 멘션 is not None: mention=멘션
                if 기본채널: target=None
                if 알림채널 is not None: target=알림채널.id
                modified=기본채널 or any(v is not None for v in (알림,멘션,알림채널))
                if modified and target and (enabled or 알림채널 is not None):
                    dest=알림채널 or guild.get_channel(target)
                    perms=dest.permissions_for(guild.me) if dest else None
                    if not perms or not perms.view_channel or not perms.send_messages:
                        await interaction.followup.send("봇이 보고 메시지를 보낼 수 있는 알림채널을 선택해 주세요.",ephemeral=True)
                        return
                    if enabled and mention and not perms.mention_everyone:
                        await interaction.followup.send("알림채널에 @everyone 권한을 주거나 멘션을 꺼 주세요.",ephemeral=True)
                        return
                if modified:
                    with self.store.db:
                        self.store.db.execute("INSERT OR REPLACE INTO dashboard_alert_settings VALUES(?,?,?,?)",
                                              (guild.id,enabled,mention,target))
            rows=[r for r in self.store.boards() if r[0]==interaction.guild_id]
            lines=[f"{TITLES[k]}: <#{c}>" for _,k,c,_ in rows]
            now_board=now_config(self.store,interaction.guild_id)
            if now_board: lines.append(f"{NOW_TITLE}: <#{now_board[1]}>")
            if not lines: lines.append("설치된 상황판 없음")
            lines.extend(["변경 알림 " + ("ON" if enabled else "OFF"),
                          "@everyone " + ("ON" if mention else "OFF"),
                          "알림 채널 " + (f"<#{target}>" if target else "각 상황판 채널")])
            await interaction.followup.send("\n".join(lines),ephemeral=True,allowed_mentions=MENTIONS)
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
            await retire_message(message)
        except (discord.HTTPException,ValueError): log.warning("Could not retire previous dashboard")

def main():
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(name)s %(message)s")
    token=os.environ.get("DISCORD_TOKEN")
    if not token: raise SystemExit("DISCORD_TOKEN 환경변수를 설정해 주세요.")
    path=Path(os.environ.get("MAPLEBOT_DB","data/maplebot.db"))
    path.parent.mkdir(parents=True,exist_ok=True)
    MapleBot(os.environ.get("NEXON_API_KEY"),path).run(token)

if __name__=="__main__": main()
