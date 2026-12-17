import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from maplebot.core import (summarize_worlds, select_sunday, event_status, active_events,
                           poster_urls, maintenance_rows, Store, KST, parse_time)
NOW = datetime(2026, 12, 18, 12, tzinfo=KST)
def event(name, start, end, i=1):
    return {"title":name,"notice_id":i,"url":f"https://maplestory.nexon.com/News/Event/Ongoing/{i}",
            "date":start,"date_event_start":start,"date_event_end":end}
def server(name,status,rating="normal",age=0):
    return {"_id":name.lower().replace(" ","-"),"name":name,"status":status,
            "latency":{"now":{"rating":rating,"value":130}},
            "last_updated":(NOW-timedelta(seconds=age)).isoformat()}
class CoreTests(unittest.TestCase):
    def test_cashshop_alone_is_not_world_health(self):
        w=summarize_worlds([{"info":{"name":"Scania","localized":{"ko":"스카니아"}},"data":[server("Cash Shop",1)]}],NOW)[0]
        self.assertEqual((w["channels"], w["other"], w["normal"]), (0,1,1))
    def test_down_delayed_unknown_and_stale_are_distinct(self):
        w=summarize_worlds([{"info":{"name":"World"},"data":[server("Channel 1",1),server("Channel 2",0),
              server("Channel 3",1,"lag"),server("Channel 4",1,age=600),server("Channel 5",None)]}],NOW)[0]
        self.assertEqual([w[k] for k in ("normal","down","slow","unknown","channels")],[1,1,1,2,5])
    def test_next_sunday_not_previous(self):
        old=event("썬데이 메이플","2026-12-13T00:00:00+09:00","2026-12-13T23:59:59+09:00")
        future=event("썬데이 메이플","2026-12-20T00:00:00+09:00","2026-12-20T23:59:59+09:00",2)
        self.assertEqual(select_sunday([old,future],NOW),future)
        self.assertEqual(event_status(future,NOW),"진행 예정")
        self.assertEqual(event_status(old,NOW),"종료")
        self.assertEqual(event_status(future,NOW+timedelta(days=2)),"진행 중")
    def test_events_exclude_expired_and_sunday(self):
        end="2026-12-20T23:59:59+09:00"
        rows=[event("겨울 이벤트","2026-12-01T00:00:00+09:00",end),
              event("지난 이벤트","2026-12-01T00:00:00+09:00","2026-12-17T23:59:59+09:00"),
              event("썬데이메이플","2026-12-20T00:00:00+09:00",end)]
        self.assertEqual([x["title"] for x in active_events(rows,NOW)],["겨울 이벤트"])
    def test_poster_only_article_official_images(self):
        html='<img src="https://lwi.nexon.com/maplestory/2026/other.png"><div class="new_board_con"><img src="https://lwi.nexon.com/maplestory/2026/sunday.png"><img src="https://evil.example/img.png"><img src="https://lwi.nexon.com/maplestory/2026/sunday.png"></div>'
        self.assertEqual(poster_urls(html,article_only=True),["https://lwi.nexon.com/maplestory/2026/sunday.png"])
    def test_maintenance_does_not_infer_completion_from_clock(self):
        notice={"title":"12/18(금) 서버 점검(03:00~09:00)","date":"2026-12-17T00:00:00+09:00"}
        rows=maintenance_rows([notice],NOW)
        self.assertEqual(rows[0][1],"예정 시간 경과 · 완료 미확인")
        rows=maintenance_rows([{**notice,"title":"[점검완료] "+notice["title"]}],NOW)
        self.assertEqual(rows[0][1],"완료 공지")
    def test_maintenance_midnight_rollover(self):
        notice={"title":"12/18(금) 서버 점검(23:00~02:00)","date":"2026-12-17T00:00:00+09:00"}
        self.assertEqual(maintenance_rows([notice],NOW+timedelta(hours=13))[0][1],"공지 기준 점검 시간")
    def test_store_persists_board_and_snapshot_across_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"test.db"
            with Store(path) as s:
                s.put_board(1,"server",2,3)
                s.put_snapshot("server",{"description":"last"},NOW)
            with Store(path) as s:
                self.assertEqual(s.boards(),[(1,"server",2,3)])
                self.assertEqual(s.get_snapshot("server")[0],{"description":"last"})
                s.put_board(1,"server",4,5)
                self.assertEqual(s.boards(),[(1,"server",4,5)])
                s.remove_board(1,"server")
                self.assertEqual(s.boards(),[])
if __name__=="__main__": unittest.main()
