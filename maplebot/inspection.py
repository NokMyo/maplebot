"""Read dated entries from the official MapleStory inspection list."""
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin
from .core import KST

URL = "https://maplestory.nexon.com/News/Notice/Inspection"


class InspectionList(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = {}
        self.notice_id = None
        self.field = None

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self.notice_id = self.field = None
        if tag == "a":
            href = dict(attrs).get("href") or ""
            match = re.fullmatch(re.escape(URL) + r"/([0-9]{1,12})/?(?:[?].*)?", urljoin(URL, href))
            if match:
                self.notice_id = int(match[1])
                self.title, self.date = [], []
                self.field = self.title
        elif tag == "dd" and self.notice_id:
            self.field = self.date

    def handle_data(self, data):
        if self.field is not None:
            self.field.append(data)

    def handle_endtag(self, tag):
        if tag in ("a","dd"):
            self.field = None
        if tag != "li" or not self.notice_id:
            return
        number = self.notice_id
        self.notice_id = self.field = None
        title = " ".join("".join(self.title).split())
        if not title:
            raise ValueError("Missing inspection title")
        posted = datetime.strptime("".join(self.date).strip(), "%Y.%m.%d").replace(tzinfo=KST)
        self.rows[number] = dict(notice_id=number, title=title, date=posted.isoformat(),
                                 url=f"{URL}/{number}")


def inspections(html):
    page = InspectionList()
    page.feed(html)
    page.close()
    if not page.rows or page.notice_id:
        raise ValueError("Invalid inspection list")
    return list(page.rows.values())


class Article(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth=0
        self.parts=[]

    def handle_starttag(self,tag,attrs):
        if tag=="div" and (self.depth or "se-contents" in (dict(attrs).get("class") or "").split()):
            self.depth+=1
        if self.depth and tag in ("p","br","li","div","tr"):
            self.parts.append("\n")

    def handle_endtag(self,tag):
        if self.depth and tag=="div":
            self.depth-=1

    def handle_data(self,data):
        if self.depth:
            self.parts.append(data)


def details(html):
    article=Article()
    article.feed(html)
    article.close()
    work,notes=[],[]
    group=None
    for raw in "".join(article.parts).splitlines():
        line=" ".join(raw.split())
        if not line: continue
        heading=re.fullmatch(r"\[(.+?)\]",line)
        if heading:
            key=heading[1].replace(" ","")
            group=work if key in ("작업내역","작업내용","점검내용","점검내역") else notes if key in ("특이사항","참고사항","유의사항","주의사항") else None
            continue
        if line.startswith("※"):
            notes.append(line[1:].strip())
        elif line.startswith(("예정된 시간","다만,","원활하고","감사합니다","GM","(20")):
            group=None
        elif group is not None:
            group.append(re.sub(r"^(?:\d+[.)]|[-•])\s*","",line))
    def concise(items):
        selected=list(dict.fromkeys(item for item in items if item))
        text=" · ".join(selected[:2])
        return text[:89]+"…" if len(text)>90 else text+(" 외" if len(selected)>2 else "")
    if any("다른 월드는" in n and not n.startswith("해당 월드") for n in notes):
        notes=[n for n in notes if not n.startswith("해당 월드를 제외한 다른 월드는")]
    return {"work":concise(work),"notes":concise(notes)}
