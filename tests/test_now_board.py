import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import json
import discord
from maplebot.core import Store, KST

NOW = datetime(2026, 12, 18, 12, tzinfo=KST)

def row(id, start=NOW + timedelta(days=1), status="scheduled", **extra):
    return {
        "id": id, "title": "Maple Now | 김창섭", "status": status,
        "start": start.isoformat() if start else None,
        "thumbnail": "https://lwi.nexon.com/maplestory/thumb.jpg",
        "url": "https://live.nexon.com/channels/23",
        "youtube_url": "https://www.youtube.com/watch?v=abcdefghijk",
        **extra,
    }

def payload(current=None, history=()):
    return {"history": list(history), "current": current}

def card(m):
    return json.dumps(m.view.to_components(), ensure_ascii=False)

class Message:
    def __init__(self,id,channel,**kwargs):
        self.id=id
        self.channel=channel
        self.pinned=False
        self.edits=0
        self.view=kwargs.get("view")
        self.content=kwargs.get("content","")
        self.mentions=kwargs.get("allowed_mentions")
    async def edit(self,**kwargs):
        self.edits+=1
        if self.channel.fail_retire and self.id==2:
            raise discord.HTTPException(SimpleNamespace(status=500,reason="Server error"),"edit")
        self.view=kwargs.get("view")
        return self
    async def delete(self):
        if self.channel.fail_retire and self.id==2:
            raise discord.HTTPException(SimpleNamespace(status=500,reason="Server error"),"delete")
        del self.channel.messages[self.id]
    async def pin(self,**kwargs):
        if self.channel.fail_pin_http:
            raise discord.HTTPException(SimpleNamespace(status=500,reason="Server error"),"pin")
        if self.channel.fail_pin:
            raise discord.Forbidden(SimpleNamespace(status=403,reason="Forbidden"),"pin")
        self.pinned=True
    async def unpin(self,**kwargs):
        self.pinned=False

class FakeChannel:
    def __init__(self,id=2):
        self.id=id
        self.messages={}
        self.sends=0
        self.fail_pin=False
        self.fail_pin_http=False
        self.fail_retire=False
    async def send(self,**kwargs):
        self.sends+=1
        m=Message(self.sends,self,**kwargs)
        self.messages[m.id]=m
        return m
    async def fetch_message(self,i):
        if i not in self.messages:
            raise discord.NotFound(SimpleNamespace(status=404,reason="Not Found"),"missing")
        return self.messages[i]

class NowBoardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"db"
        self.db = Store(self.path)
        self.addCleanup(lambda: self.db.close())
        self.ch = FakeChannel()

    async def publish(self, data, now=NOW, failed=False):
        from maplebot.now_board import publish_now
        return await publish_now(self.db,1,self.ch,data,now,failed=failed)

    def alerts(self):
        return [m for m in self.ch.messages.values() if m.content]

    async def test_initial_archive_is_individual_oldest_first_then_latest_gold(self):
        from maplebot.now_board import now_configs
        old = row("a",NOW-timedelta(days=20),"ended",title="10월 방송")
        recent = row("b",NOW-timedelta(days=2),"ended",title="11월 방송")
        latest = await self.publish(payload(history=[recent,old]))
        messages = list(self.ch.messages.values())
        self.assertEqual(len(messages),3)
        self.assertIn("10월 방송",card(messages[0]))
        self.assertIn("11월 방송",card(messages[1]))
        self.assertNotIn("최신",card(messages[0]))
        self.assertIn("예정된 방송 없음",card(latest))
        self.assertIn("Maple NOW · ◆ 최신",card(latest))
        self.assertEqual(latest.view.to_components()[0]["accent_color"],0xE9BD72)
        self.assertTrue(latest.pinned)
        self.assertEqual(now_configs(self.db),[(1,2,latest.id)])
        self.assertEqual(self.db.boards(),[])
        after=await self.publish(payload(history=[old,recent]))
        self.assertEqual(after.id,latest.id)
        self.assertEqual(self.ch.sends,3)

    async def test_schedule_and_live_alerts_are_durable_and_before_latest(self):
        scheduled=row("new")
        first=await self.publish(payload(scheduled))
        self.assertEqual(len(self.alerts()),1)
        self.assertIn("@everyone",self.alerts()[0].content)
        self.assertTrue(self.alerts()[0].mentions.everyone)
        self.assertEqual(first.id,max(self.ch.messages))
        self.assertFalse(first.mentions.everyone)
        # Restart the database connection; no duplicate notification.
        self.db.close()
        self.db=Store(self.path)
        soon=await self.publish(payload(scheduled),NOW+timedelta(hours=23,minutes=30))
        self.assertEqual(first.id,soon.id)
        self.assertIn("방송 30분 전",card(soon))
        self.assertEqual(soon.view.to_components()[0]["accent_color"],0xEFA25F)
        self.assertEqual(len(self.alerts()),1)
        live={**scheduled,"status":"live"}
        current=await self.publish(payload(live),NOW+timedelta(days=1))
        self.assertEqual(len(self.alerts()),2)
        self.assertIn("LIVE",card(current))
        self.assertNotIn("실시간 방송 진행 중",card(current))
        self.assertEqual(current.view.to_components()[0]["accent_color"],0xED646B)
        self.assertEqual(current.id,max(self.ch.messages))
        self.assertNotIn(first.id,self.ch.messages)
        self.assertEqual((await self.publish(payload(live))).id,current.id)
        self.assertEqual(len(self.alerts()),2)

    async def test_ended_live_archives_and_notifies_once(self):
        live=row("a",NOW,"live")
        latest=await self.publish(payload(live))
        ended={**live,"status":"ended"}
        after=await self.publish(payload(history=[ended]))
        self.assertNotEqual(latest.id,after.id)
        archived=self.ch.messages[latest.id]
        self.assertNotIn("최신",card(archived))
        self.assertIn("방송 종료",card(archived))
        self.assertFalse(archived.pinned)
        self.assertIn("예정된 방송 없음",card(after))
        self.assertEqual(after.id,max(self.ch.messages))
        self.assertIn("@everyone 메이플 NOW 방송이 종료",self.alerts()[-1].content)
        self.assertEqual((await self.publish(payload(history=[ended]))).id,after.id)
        self.assertEqual(len(self.alerts()),2)

    async def test_schedule_revision_notifies_once_before_latest(self):
        await self.publish(payload(row("a")))
        changed=payload(row("a",NOW+timedelta(days=2)))
        latest=await self.publish(changed)
        await self.publish(changed)
        self.assertEqual(latest.id,max(self.ch.messages))
        self.assertEqual(len(self.alerts()),2)
        self.assertIn("@everyone 메이플 NOW 방송 정보",self.alerts()[-1].content)

    async def test_failure_never_announces_or_claims_no_schedule(self):
        initial=await self.publish(None,failed=True)
        self.assertIn("방송 정보 확인 불가",card(initial))
        self.assertNotIn("예정된 방송 없음",card(initial))
        latest=await self.publish(payload(row("a",NOW,"live")))
        before=len(self.alerts())
        stale=await self.publish(None,failed=True)
        self.assertEqual(stale.id,latest.id)
        self.assertIn("마지막 확인 정보",card(stale))
        self.assertIn("방송 정보 확인 불가",card(stale))
        self.assertNotIn("예정된 방송 없음",card(stale))
        self.assertNotIn("● LIVE",card(stale))
        self.assertEqual(len(self.alerts()),before)

    async def test_pin_permission_failure_still_tracks_latest(self):
        self.ch.fail_pin=True
        m=await self.publish(payload())
        self.assertFalse(m.pinned)
        self.assertEqual((await self.publish(payload())).id,m.id)

    async def test_pause_remove_reinstall_preserves_alert_dedup(self):
        from maplebot.now_board import pause_now, remove_now, now_config
        scheduled=row("a")
        m=await self.publish(payload(scheduled))
        await pause_now(self.db,1,self.ch)
        self.assertIn("자동 갱신이 중지",card(m))
        self.assertFalse(m.pinned)
        self.assertEqual(remove_now(self.db,1),(1,2,m.id))
        self.assertIsNone(now_config(self.db,1))
        self.ch=FakeChannel(3)
        after=await self.publish(payload(scheduled))
        self.assertEqual(len(self.alerts()),0)
        self.assertTrue(after.pinned)
        self.assertEqual(now_config(self.db,1),(1,3,after.id))

    async def test_invalid_or_missing_external_links_never_fake_direct_replay(self):
        m=await self.publish(payload(history=[row("a",NOW,"ended",url="https://evil.invalid/x",youtube_url="http://bad",thumbnail="https://[broken")]))
        archive=list(self.ch.messages.values())[0]
        self.assertNotIn("evil.invalid",card(archive))
        self.assertNotIn("http://bad",card(archive))
        self.assertNotIn("https://[broken",card(archive))
        self.assertIn("전체 방송 목록",card(archive))
        self.assertNotIn("다시보기 ↗",card(archive))
        self.assertTrue(m.pinned)

    async def test_live_alert_uses_exact_video_link_only_everyone_allowed(self):
        live=row("video",NOW,"live",url="https://www.youtube.com/watch?v=abcdefghijk")
        m=await self.publish(payload(live))
        alert=self.alerts()[0]
        self.assertIn("https://www.youtube.com/watch?v=abcdefghijk",alert.content)
        self.assertTrue(alert.mentions.everyone)
        self.assertFalse(alert.mentions.users)
        self.assertFalse(alert.mentions.roles)
        self.assertFalse(m.mentions.everyone)

    async def test_failed_pin_or_transient_retire_does_not_leave_latest_duplicate(self):
        scheduled=row("a")
        old=await self.publish(payload(scheduled))
        self.ch.fail_pin_http=True
        self.ch.fail_retire=True
        latest=await self.publish(payload({**scheduled,"status":"live"}))
        self.assertEqual(latest.id,max(self.ch.messages))
        self.assertIn(old.id,self.ch.messages)
        self.ch.fail_retire=False
        self.ch.fail_pin_http=False
        after=await self.publish(payload({**scheduled,"status":"live"}))
        self.assertEqual(after.id,latest.id)
        self.assertNotIn(old.id,self.ch.messages)
        self.assertTrue(after.pinned)
        self.assertEqual(len(self.alerts()),2)

    async def test_date_only_archive_preserves_exact_confirmed_time(self):
        live=row("a",NOW,"live")
        await self.publish(payload(live))
        date_only={**live,"status":"ended","start":NOW.replace(hour=0).isoformat(),"date_only":True}
        latest=await self.publish(payload(history=[date_only]))
        archive=next(m for m in self.ch.messages.values() if m.id!=latest.id and m.view)
        self.assertIn("12:00 (KST)",card(archive))
        edits=archive.edits
        await self.publish(payload(history=[date_only]))
        self.assertIn("12:00 (KST)",card(archive))
        self.assertEqual(edits,archive.edits)

    async def test_date_only_with_different_day_does_not_reuse_stale_time(self):
        live=row("a",NOW,"live")
        await self.publish(payload(live))
        date_only={**live,"status":"ended","start":(NOW+timedelta(days=1)).replace(hour=0).isoformat(),"date_only":True}
        latest=await self.publish(payload(history=[date_only]))
        archive=next(m for m in self.ch.messages.values() if m.id!=latest.id and m.view)
        self.assertNotIn("(KST)",card(archive))

    async def test_date_only_replay_does_not_claim_midnight_or_wrong_platform(self):
        history=[row("a",NOW,"ended",date_only=True,url="https://www.youtube.com/watch?v=abcdefghijk")]
        await self.publish(payload(history=history))
        archive=list(self.ch.messages.values())[0]
        self.assertNotIn("(KST)",card(archive))
        self.assertIn("유튜브 다시보기",card(archive))
        self.assertNotIn("넥슨 다시보기",card(archive))

    async def test_missing_old_latest_is_recreated_without_duplicate_alert(self):
        scheduled=row("a")
        first=await self.publish(payload(scheduled))
        await first.delete()
        new=await self.publish(payload(scheduled))
        self.assertNotEqual(new.id,first.id)
        self.assertEqual(len(self.alerts()),1)

    async def test_overdue_scheduled_not_guessed_live_or_alerted(self):
        m=await self.publish(payload(row("a",NOW-timedelta(minutes=2))))
        self.assertIn("방송 시작 확인 대기",card(m))
        self.assertNotIn("● LIVE",card(m))
        self.assertEqual(len(self.alerts()),0)


    async def test_community_to_video_preserves_schedule_alert_and_nexon_button(self):
        schedule=row("community:post1",post_id="post1",nexon_url="https://nexon.link/bHU",youtube_url=None)
        first=await self.publish(payload(schedule))
        self.assertIn("https://nexon.link/bHU",card(first))
        video=row("video1",post_id="post1",nexon_url="https://nexon.link/bHU")
        await self.publish(payload(video))
        self.assertEqual(len(self.alerts()),1)
        await self.publish(payload({**video,"status":"live"}),NOW+timedelta(days=1))
        self.assertEqual(len(self.alerts()),2)
        await self.publish(payload(history=[{**video,"status":"ended"}]),NOW+timedelta(days=1))
        self.assertIn("https://nexon.link/bHU",card([m for m in self.ch.messages.values() if m.view][-2]))
        self.assertEqual(len(self.alerts()),3)
        self.assertIsNotNone(self.db.db.execute("SELECT 1 FROM now_alerts WHERE event='video1' AND kind='scheduled'").fetchone())

    async def test_migrate_prior_video_alert_when_community_only_remains(self):
        video=row("video1")
        await self.publish(payload(video))
        # Simulate historical ledger written by v1.3.0.
        with self.db.db:
            self.db.db.execute("DELETE FROM now_alerts WHERE event != 'video1'")
        await self.publish(payload(row("community:post1",post_id="post1",youtube_url=None)))
        self.assertEqual(len(self.alerts()),1)

    async def test_community_link_wrong_host_ignored(self):
        m=await self.publish(payload(row("community:post1",nexon_url="https://nexon.link.evil.invalid/bHU")))
        self.assertNotIn("evil.invalid",card(m))

    async def test_known_community_link_survives_source_window_and_replay(self):
        video=row("video1",post_id="post1",nexon_url="https://nexon.link/bHU")
        await self.publish(payload(video))
        plain=row("video1",status="live")
        live=await self.publish(payload(plain),NOW+timedelta(days=1))
        self.assertIn("https://nexon.link/bHU",card(live))
        await self.publish(payload(history=[{**plain,"status":"ended"}]),NOW+timedelta(days=1))
        archive=[m for m in self.ch.messages.values() if m.view][-2]
        self.assertIn("https://nexon.link/bHU",card(archive))
        await self.publish(payload(history=[{**plain,"status":"ended"}]),NOW+timedelta(days=1))
        self.assertIn("https://nexon.link/bHU",card(archive))

    async def test_distinct_video_ids_on_same_day_each_alert(self):
        first=row("video1")
        second=row("video2",NOW+timedelta(days=1,hours=2))
        await self.publish(payload(first))
        await self.publish(payload(second))
        self.assertEqual(len(self.alerts()),2)

    async def test_first_video_seen_live_backfills_scheduled_alias(self):
        scheduled=row("community:post1",post_id="post1")
        await self.publish(payload(scheduled))
        video=row("video1",post_id="post1",status="live")
        await self.publish(payload(video),NOW+timedelta(days=1))
        self.assertEqual(len(self.alerts()),2)
        self.assertIsNotNone(self.db.db.execute("SELECT 1 FROM now_alerts WHERE event='video1' AND kind='scheduled'").fetchone())

    async def test_community_failure_keeps_verified_live_visible(self):
        verified=row("video1",NOW,status="live")
        m=await self.publish({**payload(verified),"community_error":True})
        self.assertIn("● LIVE",card(m))
        self.assertIn("커뮤니티 공지 확인 불가",card(m))
        self.assertEqual(len(self.alerts()),1)

    async def test_community_error_still_archives_confirmed_ended_video(self):
        live=row("video1",NOW,status="live")
        await self.publish(payload(live))
        latest=await self.publish({**payload(history=[{**live,"status":"ended"}]),"community_error":True})
        self.assertIn("방송 정보 확인 불가",card(latest))
        self.assertNotIn("마지막 확인 정보",card(latest))
        self.assertTrue(any("방송 종료" in card(m) for m in self.ch.messages.values() if m.view))
        self.assertEqual(len(self.alerts()),2)

    async def test_new_post_for_same_exact_community_schedule_is_not_new_broadcast(self):
        await self.publish(payload(row("community:post1",post_id="post1")))
        await self.publish(payload(row("community:post2",post_id="post2")))
        self.assertEqual(len(self.alerts()),1)

if __name__=="__main__":
    unittest.main()
