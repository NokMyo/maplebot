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
    def test_sunday_galleries_keep_each_original_url_and_links(self):
        urls=[f"https://lwi.nexon.com/maplestory/original{i}.png" for i in range(12)]
        v,p=parts("sunday",{"event":event("썬데이 메이플",2,3,7),"images":urls})
        galleries=[x for x in p if x["type"]==12]
        self.assertEqual([x["items"][0]["media"]["url"] for x in galleries],urls[:10])
        self.assertTrue(all(len(x["items"])==1 for x in galleries))
        self.assertIn("공식 이벤트 페이지",texts(p))
        self.assertIn("원본 이미지",texts(p))
        self.assertIn("외 2장",texts(p))
        self.assertLessEqual(v.total_children_count,40)
        self.assertLessEqual(v.content_length(),4000)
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
        self.assertIn("07:00",texts(p)); self.assertIn("17:00",texts(p)); self.assertIn("공식 공지",texts(p))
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
