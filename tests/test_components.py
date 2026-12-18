"""Native Components V2 payload contracts."""
import unittest
from discord.http import handle_message_parameters
from maplebot.boards import render
from maplebot.components import build_layout
from test_design import NOW, event, notice, probe

def walk(items):
    for item in items:
        yield item
        yield from walk(item.get("components",[]))

def parts(kind,payload,failed=False):
    view=build_layout(kind,render(kind,payload,NOW,NOW,failed))
    return view,list(walk(view.to_components()))

def texts(items):
    return "\n".join(i.get("content","") for i in items)

class ComponentTests(unittest.TestCase):
    def test_all_five_boards_use_native_components_and_limits(self):
        for kind,payload in (("server",None),("sunday",{"event":None}),("event",[]),("maintenance",[]),("update",[])):
            with self.subTest(kind=kind):
                v,p=parts(kind,payload)
                self.assertTrue(v.has_components_v2())
                with handle_message_parameters(view=v) as request:
                    self.assertTrue(request.payload["flags"] & (1<<15))
                    self.assertNotIn("embeds",request.payload)
                    self.assertNotIn("content",request.payload)
                self.assertEqual(p[0]["type"],17)
                self.assertIn("accent_color",p[0])
                self.assertIn("## ",texts(p))
                self.assertLessEqual(v.total_children_count,40)
                self.assertLessEqual(v.content_length(),4000)
                self.assertNotIn("갱신 실패",texts(p))
                self.assertIn("갱신 실패",texts(parts(kind,payload,True)[1]))
    def test_sunday_single_gallery_and_native_links(self):
        urls=[f"https://lwi.nexon.com/maplestory/original{i}.png" for i in range(12)]
        v,p=parts("sunday",{"event":event("썬데이 메이플",2,3,7),"images":urls})
        galleries=[x for x in p if x["type"]==12]
        self.assertEqual([x["items"][0]["media"]["url"] for x in galleries],urls[:1])
        self.assertTrue(all(len(x["items"])==1 for x in galleries))
        buttons={x["label"]:x["url"] for x in p if x["type"]==2}
        self.assertEqual(buttons,{"공식 이벤트 페이지":"https://maplestory.nexon.com/News/Event/Ongoing/7","원본 이미지 보기":urls[0]})
        self.assertIn("최신",texts(p))
        self.assertLessEqual(v.total_children_count,40)
        self.assertLessEqual(v.content_length(),4000)
    def test_sunday_large_left_aligned_date_and_original_buttons(self):
        url="https://lwi.nexon.com/maplestory/original.png?raw=1"
        view,p=parts("sunday",{"event":event("썬데이 메이플",2,2,7),"images":[url]},True)
        self.assertEqual(len(view.to_components()),1)
        children=view.to_components()[0]["components"]
        self.assertIn("## 12월 20일 일요일",texts(p))
        self.assertIn("◆ 최신",texts(p))
        self.assertEqual(children[-1]["type"],1)
        self.assertEqual([b["style"] for b in children[-1]["components"]],[5,5])
        self.assertEqual(children[-1]["components"][1]["url"],url)
        self.assertIn("갱신 실패",texts(p))

    def test_sunday_missing_or_invalid_data_has_safe_official_link(self):
        row=event("썬데이 메이플",0,0,7)
        row["date_event_start"]=None
        row["url"]="https://[invalid"
        view,p=parts("sunday",{"event":row,"images":["https://invalid.example/poster.png"]})
        self.assertIn("개최일 미확인",texts(p))
        self.assertNotIn("최신",texts(p))
        self.assertFalse(any(x["type"]==12 for x in p))
        self.assertEqual([x["url"] for x in p if x["type"]==2],["https://maplestory.nexon.com/News/Event/Ongoing"])

    def test_sunday_long_original_keeps_gallery_without_invalid_button(self):
        url="https://lwi.nexon.com/maplestory/original.png?raw="+"x"*600
        _,p=parts("sunday",{"event":event("썬데이 메이플",2,2,7),"images":[url]})
        self.assertEqual([x["items"][0]["media"]["url"] for x in p if x["type"]==12],[url])
        self.assertEqual(len([x for x in p if x["type"]==2]),1)

    def test_server_order_and_legend(self):
        payload=[{"info":{"_id":name,"name":name},"data":[probe("channel-1","Channel 1")]} for name in ["스카니아","제니스","루나"]]
        _,p=parts("server",payload)
        t=texts(p)
        self.assertLess(t.index("스카니아"),t.index("제니스"))
        self.assertLess(t.index("제니스"),t.index("루나"))
        self.assertIn("로그인 서버",t); self.assertIn("137 ms",t)
        self.assertIn("수집된 채널 기준",t); self.assertNotIn("비공식",t)
    def test_events_and_maintenance_separators(self):
        _,p=parts("event",[event("종료 임박",-1,2,1),event("다음 이벤트",2,30,2)])
        self.assertIn("##",texts(p)); self.assertIn("곧 종료",texts(p)); self.assertIn("진행 예정",texts(p))
        self.assertGreaterEqual(sum(x["type"]==14 for x in p),2)
        _,p=parts("maintenance",[{"title":"12/18(금) 서버 점검(07:00~17:00)","date":"2026-12-17T00:00:00+09:00","url":"https://maplestory.nexon.com/News/Notice/123"}])
        self.assertIn("07:00",texts(p)); self.assertIn("17:00",texts(p)); self.assertIn("공식 점검 공지 보기",[item.get("label") for item in p if item["type"]==2])
    def test_maintenance_three_states_use_native_link_button_and_twenty_segments(self):
        url="https://maplestory.nexon.com/News/Notice/123"
        for title,color,expected_bar,percent in [
            ("12/24(목) 서버 점검(03:00~09:00)",0xEBC36E,None,None),
            ("12/18(금) 서버 점검(03:00~18:00)",0xE5A568,"████████████░░░░░░░░","60%"),
            ("[점검 완료] 12/17(목) 서버 점검(03:00~09:00)",0x64CA9A,"████████████████████","100%")]:
            with self.subTest(title=title):
                v,p=parts("maintenance",[{"title":title,"date":"2026-12-17T00:00:00+09:00","url":url}])
                self.assertEqual(p[0]["accent_color"],color)
                self.assertIn("## 03:00 — "+("18:00" if percent=="60%" else "09:00"),texts(p))
                buttons=[x for x in p if x["type"]==2]
                self.assertEqual(len(buttons),1)
                self.assertEqual(buttons[0]["style"],5)
                self.assertEqual(buttons[0]["url"],url)
                self.assertEqual(buttons[0]["label"],"공식 점검 공지 보기")
                self.assertNotIn("custom_id",buttons[0])
                if expected_bar:
                    self.assertIn(expected_bar,texts(p))
                    self.assertIn(percent,texts(p))
                    self.assertEqual(texts(p).count("█")+texts(p).count("░"),20)
                else:
                    self.assertNotIn("█",texts(p)); self.assertNotIn("░",texts(p))
                self.assertLessEqual(v.total_children_count,40)
    def test_maintenance_expired_cancelled_and_unknown_never_report_complete(self):
        for title in ["12/18(금) 서버 점검(03:00~09:00)","12/18(금) 서버 점검(03:00~12:00)","[취소] 12/18(금) 서버 점검 종료 안내(03:00~09:00)","서버 점검 안내"]:
            with self.subTest(title=title):
                _,p=parts("maintenance",[{"title":title,"date":"2026-12-17T00:00:00+09:00","url":"https://example.invalid/notice"}],True)
                t=texts(p)
                self.assertNotIn("100%",t); self.assertNotIn("█",t)
                self.assertIn("갱신 실패",t)
                links=[x for x in p if x["type"]==2]
                self.assertEqual(len(links),1)
                self.assertEqual(links[0]["url"],"https://maplestory.nexon.com/News/Notice")
                self.assertEqual(links[0]["label"],"공식 공지 목록 보기")
    def test_confirmed_completion_with_unavailable_schedule_still_has_full_bar(self):
        _,p=parts("maintenance",[{"title":"서버 점검 완료 안내","date":"2026-12-17T00:00:00+09:00","url":"https://maplestory.nexon.com/News/Notice/123"}])
        self.assertIn("100%",texts(p))
        self.assertIn("████████████████████",texts(p))
        self.assertNotIn(" — ",texts(p))
    def test_maintenance_overlong_article_url_falls_back_to_listing(self):
        url="https://maplestory.nexon.com/News/Notice/123?x="+"a"*500
        _,p=parts("maintenance",[{"title":"서버 점검 완료 안내","date":"2026-12-17T00:00:00+09:00","url":url}])
        links=[x for x in p if x["type"]==2]
        self.assertEqual(len(links),1)
        self.assertEqual(links[0]["url"],"https://maplestory.nexon.com/News/Notice")
        self.assertEqual(links[0]["label"],"공식 공지 목록 보기")
    def test_malformed_or_non_notice_link_uses_official_listing(self):
        for url in ("http://[broken","https://maplestory.nexon.com:invalid/News/Notice/123",
                    "https://maplestory.nexon.com/News/Event/Ongoing/123"):
            with self.subTest(url=url):
                _,p=parts("maintenance",[{"title":"서버 점검 완료 안내","date":"2026-12-17T00:00:00+09:00","url":url}])
                self.assertEqual([x["url"] for x in p if x["type"]==2],["https://maplestory.nexon.com/News/Notice"])
    def test_newer_terminal_notice_supersedes_same_window_not_other_window(self):
        old={"title":"12/18(금) 서버 점검(07:00~17:00)","date":"2026-12-17T00:00:00+09:00","url":"https://maplestory.nexon.com/News/Notice/123"}
        for status in ("완료","취소"):
            terminal={**old,"title":f"[점검 {status}] "+old["title"],"date":"2026-12-18T11:00:00+09:00","url":"https://maplestory.nexon.com/News/Notice/124"}
            with self.subTest(status=status):
                _,p=parts("maintenance",[old,terminal])
                self.assertEqual([x["url"] for x in p if x["type"]==2],[terminal["url"]])
                self.assertEqual("100%" in texts(p),status=="완료")
        other={**old,"title":"12/18(금) 서버 점검(08:00~18:00)","date":"2026-12-17T02:00:00+09:00","url":"https://maplestory.nexon.com/News/Notice/125"}
        _,p=parts("maintenance",[old,terminal,other])
        self.assertEqual([x["url"] for x in p if x["type"]==2],[other["url"]])
    def test_maintenance_overnight_time_keeps_end_date(self):
        _,p=parts("maintenance",[{"title":"12/18(금) 서버 점검(23:00~02:00)","date":"2026-12-17T00:00:00+09:00","url":"https://maplestory.nexon.com/News/Notice/123"}])
        self.assertIn("## 23:00 — 12.19 (토) 02:00",texts(p))
    def test_patch_order_and_limits_with_long_details(self):
        rows=[]
        for version in ["1.2.420","1.2.421","1.2.422"]:
            for i in range(8):
                rows.append(notice(version,"2026-12-17T09:00:00+09:00",i+1,[str(i)+str(j)+"긴 변경"*28 for j in range(12)],"분류"+str(i)))
        v,p=parts("update",rows,True); t=texts(p)
        self.assertLess(t.index("1.2.420"),t.index("1.2.421"))
        self.assertLess(t.index("1.2.421"),t.index("1.2.422"))
        self.assertEqual(t.count("· 최신"),1)
        self.assertIn("갱신 실패",t); self.assertIn("주요 수정 내역",t)
        self.assertLessEqual(v.content_length(),4000)
        self.assertLessEqual(v.total_children_count,40)
