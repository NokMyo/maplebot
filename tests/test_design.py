"""Verify the actual embed payloads against the accepted dashboard designs."""
import unittest
from datetime import datetime,timedelta
from maplebot.boards import render
from maplebot.core import KST
from maplebot.sources import Sources
from maplebot.core import patch_headings
NOW=datetime(2026,12,18,12,tzinfo=KST)
def event(name,days_start,days_end,i):
    return {"title":name,"url":f"https://maplestory.nexon.com/News/Event/Ongoing/{i}",
            "date_event_start":(NOW+timedelta(days=days_start)).isoformat(),
            "date_event_end":(NOW+timedelta(days=days_end)).isoformat(),"notice_id":i}
def notice(version, date, i, headings, category="컨텐츠"):
    return {"title":f"클라이언트 {version} 업데이트 안내 ({category})",
            "date":date,"url":f"https://maplestory.nexon.com/News/Update/{i}",
            "notice_id":i,"headings":headings}
def probe(id,name,state=1,age=0,value=137):
    return {"_id":id,"name":name,"status":state,"latency":{"now":{"rating":"normal","value":value}},
            "last_updated":(NOW-timedelta(seconds=age)).isoformat()}
class DesignTests(unittest.TestCase):
    def test_server_compact_and_does_not_show_cashshop_latency_as_world(self):
        payload=[{"info":{"_id":"scania","localized":{"ko":"스카니아"}},"data":[probe("cash-shop","Cash Shop",value=123)]},
                 {"info":{"_id":"zenith","localized":{"ko":"제니스"}},"data":[probe("channel-1","Channel 1"),probe("cash-shop","Cash Shop",0,value=200)]}]
        e=render("server",payload,NOW,NOW)[0].to_dict()
        lines=e["description"].splitlines()
        scania=next(l for l in lines if "스카니아" in l)
        zenith=next(l for l in lines if "제니스" in l)
        self.assertIn("⚪",scania)
        self.assertNotIn("123",scania)
        self.assertIn("🟢",zenith)
        self.assertIn("137 ms",zenith)
        self.assertNotIn("정상 1",zenith)
        self.assertEqual(e["color"],0x63C9A0)
    def test_server_stale_or_empty_channels_are_unknown(self):
        payload=[{"info":{"_id":"example","name":"World"},"data":[probe("channel-1","Channel 1",age=600)]}]
        e=render("server",payload,NOW,NOW)[0].to_dict()
        line=next(l for l in e["description"].splitlines() if "World" in l)
        self.assertIn("⚪",line)
        self.assertNotIn("137",line)
    def test_event_sections_and_deadline_order(self):
        payload=[event("later",-2,30,1),event("soon two",-1,9,2),event("future",2,5,3),
                 event("soon one",-3,2,4),event("ended",-5,-1,5),event("썬데이 메이플",1,2,6)]
        e=render("event",payload,NOW,NOW)[0].to_dict()
        text=e["description"]
        self.assertLess(text.index("곧 종료되는 이벤트"),text.index("진행 중인 이벤트"))
        self.assertLess(text.index("soon one"),text.index("soon two"))
        self.assertLess(text.index("진행 예정 이벤트"),text.index("future"))
        self.assertNotIn("ended",text)
        self.assertNotIn("썬데이 메이플",text)
        self.assertIn("12.20 (일)",text)
        self.assertNotIn("D-",text)
        self.assertEqual(e["color"],0xB6A4E8)
    def test_update_groups_versions_and_labels_only_newest(self):
        old=notice("1.2.421","2026-12-01T09:00:00+09:00",1,["이전 수정"])
        new1=notice("1.2.422","2026-12-17T09:00:00+09:00",2,["새 수정","중복"])
        new2=notice("1.2.422","2026-12-17T09:00:00+09:00",3,["중복","이벤트 추가"],"이벤트")
        embeds=render("update",[old,new2,new1],NOW,NOW)
        self.assertEqual(len(embeds),2)
        self.assertEqual(embeds[0].title,"1.2.422 · 최신")
        self.assertEqual(embeds[1].title,"1.2.421")
        self.assertIn("새 수정",embeds[0].description)
        self.assertIn("이벤트 추가",embeds[0].description)
        self.assertEqual(embeds[0].description.count("중복"),1)
        self.assertIn("/2",embeds[0].description)
        self.assertIn("/3",embeds[0].description)
        self.assertEqual(int(embeds[0].color),0x86A9E8)
        self.assertEqual(int(embeds[1].color),0x62666F)
    def test_no_invented_update_details_for_unavailable_article(self):
        rows=[notice("1.2.422","2026-12-17T09:00:00+09:00",2,[])]
        e=render("update",rows,NOW,NOW)[0].to_dict()
        self.assertIn("원문",e["description"])
        self.assertIn("미확인",e["description"])
    def test_sunday_gold_and_status_and_original_image(self):
        row=event("썬데이 메이플",2,3,7)
        url="https://lwi.nexon.com/maplestory/2026/poster.png"
        e=render("sunday",{"event":row,"images":[url]},NOW,NOW)[0].to_dict()
        self.assertEqual(e["color"],0xE8B66A)
        self.assertIn("진행 예정",e["description"])
        self.assertEqual(e["image"]["url"],url)
        self.assertIn("공식 이벤트 페이지",e["description"])
    def test_maintenance_expired_window_not_claimed_complete(self):
        row={"title":"12/18(금) 서버 점검(03:00~09:00)","date":"2026-12-17T00:00:00+09:00","url":"https://maplestory.nexon.com/News/Notice/123"}
        e=render("maintenance",[row],NOW,NOW)[0].to_dict()
        self.assertIn("완료 미확인",e["description"])
        self.assertNotIn("✅ 점검 완료",e["description"])
        self.assertEqual([f["value"] for f in e["fields"]][:2],["03:00","09:00"])
        self.assertEqual(e["color"],0xDF916B)
    def test_patch_headings_only_extract_toc_not_nav_or_body(self):
        html='<a href="#toc_else">외부 메뉴</a><div class="new_board_con"><a href="#toc_1"><span>새 콘텐츠</span></a><a data-href="#toc_2">개선 &amp; 수정</a><a href="#toc_1">새 콘텐츠</a><p>개별 설명 내용</p></div>'
        self.assertEqual(patch_headings(html,article_only=True),["새 콘텐츠","개선 & 수정"])
    def test_patch_fallback_headings_not_paragraphs(self):
        html='<div class="new_board_con"><h2>신규 지역</h2><p>자세한 문장</p><h3>오류 수정</h3></div>'
        self.assertEqual(patch_headings(html,article_only=True),["신규 지역","오류 수정"])

class FakeResponse:
    def __init__(self,payload,status=200): self.payload=payload; self.status=status
    async def __aenter__(self): return self
    async def __aexit__(self,*args): pass
    async def json(self,**kwargs): return self.payload
    async def text(self): return self.payload

class PatchSession:
    def __init__(self,rows): self.rows=rows; self.calls=[]
    def get(self,url,**kw):
        self.calls.append((url,kw))
        if url.endswith("/notice-update"):
            return FakeResponse({"update_notice":self.rows})
        if url.endswith("/notice-update/detail"):
            if kw.get("params",{}).get("notice_id")==11:
                return FakeResponse({"contents":'<a href="#toc_1">공식 변경 항목</a>'})
            return FakeResponse({},404)
        if url.endswith("/12"):
            return FakeResponse('<div class="new_board_con"><a href="#toc_1">공식 페이지 소제목</a></div>')
        raise AssertionError(url)

class PatchSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_enriches_notices_from_official_detail_and_page(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from maplebot.core import Store
        rows=[notice("1.2.422","2026-12-17T09:00:00+09:00",11,[]),
              notice("1.2.422","2026-12-17T09:00:00+09:00",12,[])]
        session=PatchSession(rows)
        with TemporaryDirectory() as d, Store(Path(d)/"db") as store:
            payload=await Sources(session,"test-key",store).fetch("update")
        self.assertEqual({r["notice_id"]:r["headings"] for r in payload},
                         {11:["공식 변경 항목"],12:["공식 페이지 소제목"]})
        self.assertTrue(any(url.endswith("/12") for url,kw in session.calls))
        for url,kw in session.calls:
            if "maplestory.nexon.com" in url:
                self.assertNotIn("x-nxopen-api-key",kw.get("headers",{}))

if __name__=="__main__":unittest.main()
