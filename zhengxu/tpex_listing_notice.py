"""Verify first-listing price-band exceptions from a specific TPEx announcement."""

from base64 import b64encode
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from html.parser import HTMLParser
import re
from urllib.parse import urlencode

import requests


SOURCE = "https://dsp.tpex.org.tw/web/announcement/announcement_detail.php"
NOTICE_NUMBER = re.compile(r"[0-9]{11}")


@dataclass(frozen=True)
class TpexListingNotice:
    first_day: date
    source: str
    fingerprint: str


class _NoticeText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.ignored = False

    def handle_starttag(self, tag, attributes):
        if tag in {"script", "style"}:
            self.ignored = True

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.ignored = False

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)


def read_tpex_listing_notice(number, code, *, fetch=None):
    if not isinstance(number, str) or not NOTICE_NUMBER.fullmatch(number) or not re.fullmatch(r"[0-9]{4}", code):
        raise ValueError("請輸入櫃買中心初次掛牌公告的 11 位公文字號。")
    params = {
        "content_file": b64encode(f"{number}.html".encode()).decode(),
        "content_number": b64encode(number.encode()).decode(),
    }
    source = SOURCE + "?" + urlencode(params)
    try:
        response = (fetch or requests.get)(SOURCE, params=params, timeout=(3, 8), allow_redirects=False)
        if response.status_code != 200 or not 1 <= len(response.content) <= 512_000:
            raise ValueError("Unexpected TPEx notice response")
        parser = _NoticeText()
        parser.feed(response.content.decode("utf-8"))
        parser.close()
        text = re.sub(r"\s+", "", "".join(parser.parts))
    except (requests.RequestException, ValueError) as error:
        raise ValueError("櫃買中心初次掛牌公告暫時無法核對。") from error

    match = re.search(r"上櫃股票開始買賣日期[:：]([0-9]{3})年([0-9]{1,2})月([0-9]{1,2})日", text)
    if (not re.search(rf"發文字號[:：][^。]{{0,18}}第{number}號", text)
            or not re.search(r"初次上櫃掛牌[^。]{0,45}(?:五|5)個(?:交易|營業)日[^。]{0,12}無漲跌幅限制", text)
            or not re.search(rf"上櫃股票代號及簡稱[:：]\(一\)代號[:：]{code}[。\.]", text)
            or match is None):
        raise ValueError("公告的公文字號、上櫃代碼、掛牌日或首五日限制無法核對。")
    year, month, day = map(int, match.groups())
    return TpexListingNotice(date(year + 1911, month, day), source, sha256(response.content).hexdigest())
