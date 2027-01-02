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
