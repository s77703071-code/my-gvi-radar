"""Match historical market price bands to exact TWSE trading dates."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
from time import monotonic

import requests

from .backtest_execution import NUMBER, validate_price_limits


FIRST_AVAILABLE = date(2005, 12, 19)
VARIATION = "https://www.twse.com.tw/rwd/zh/variation/"
BAND_FIELDS = (
    "證券代號", "證券名稱", "漲停價", "開盤競價基準", "跌停價", "開盤競價基準", "收盤價",
    "買進揭示價", "賣出揭示價", "最近成交日", "可否零股交易",
)
IPO_FIELDS = (
    "證券代號", "證券名稱", "執行起始日", "執行到期日", "承銷價", "過額配售數量",
    "代碼別(註)", "承銷商名稱", "買賣別", "成交價", "成交數量", "累積成交數量",
)
EMPTY_REPORT = "很抱歉，沒有符合條件的資料!"
EXTREME_BOUNDS = (Decimal("9995"), Decimal("0.01"))


@dataclass(frozen=True)
class VerifiedDailyBounds:
    bounds: tuple
    observed_at: datetime
    fingerprint: str


def _report_rows(document, day, fields, *, allow_empty=False):
    if isinstance(document, dict) and allow_empty and document.get("stat")==EMPTY_REPORT and document.get("total")==0:
        return ()
    if (not isinstance(document, dict) or document.get("stat")!="OK" or document.get("date")!=day.strftime("%Y%m%d")
            or document.get("fields")!=list(fields) or not isinstance(document.get("data"), list)
            or not 1 <= len(document["data"]) <= 10000 or document.get("total")!=len(document["data"])):
        raise ValueError(f"{day} 證交所報表日期、欄位或筆數無法核對。")
    if any(not isinstance(row,list) or len(row)!=len(fields) for row in document["data"]):
        raise ValueError(f"{day} 證交所報表的列格式無法核對。")
    return document["data"]


def _price(raw):
    value = str(raw).strip()
    if not NUMBER.fullmatch(value):
        raise ValueError("漲跌停價格缺漏或格式無效。")
    return Decimal(value.replace(",",""))


def parse_twse_price_limits(document, day, symbol):
    code = symbol.removesuffix(".TW")
    rows = [row for row in _report_rows(document,day,BAND_FIELDS) if row[0]==code]
    if len(rows)!=1:
        raise ValueError(f"{day} 無法取得唯一符合 {symbol} 的漲跌停紀錄。")
    upper, lower = _price(rows[0][2]), _price(rows[0][4])
    if not 0 < lower < upper:
        raise ValueError(f"{day} 漲跌停價無法核對。")
    return upper, lower


def _ipo_day(raw):
    if not isinstance(raw,str) or not re.fullmatch(r"[0-9]{3}/[0-9]{2}/[0-9]{2}", raw):
        raise ValueError("首五日報表的起迄日期無法核對。")
    year, month, day = map(int, raw.split("/"))
    return date(year+1911, month, day)


def _ipo_evidence(document, report_day, trade_day, symbol):
    code = symbol.removesuffix(".TW")
    spans = {(_ipo_day(row[2]),_ipo_day(row[3]))
             for row in _report_rows(document,report_day,IPO_FIELDS,allow_empty=True) if row[0]==code}
    exact = [(start,end) for start,end in spans if start <= report_day <= trade_day <= end]
    if len(exact)>1 or any(end<start for start,end in spans):
        raise ValueError("證交所首五日名單的日期範圍互相矛盾。")
    return exact[0] if exact else None


def read_twse_price_limits(symbol, history, *, fetch=None, monotonic_clock=monotonic):
    dates = tuple(history.index.date)
    if (not re.fullmatch(r"[0-9]{4}\.TW",symbol) or not dates or dates[0]<FIRST_AVAILABLE
            or list(dates)!=sorted(set(dates))):
        raise ValueError("請選擇證交所上市普通股及 2005 年 12 月 19 日起的有效交易日。")
    deadline = monotonic_clock() + 45
    evidence, prices, ipo_reports = [], [], {}

    def retrieve(kind, day, request):
        if monotonic_clock() >= deadline:
            raise ValueError("取得漲跌停資料逾時，請縮短日期範圍。")
        params = {"response":"json","date":day.strftime("%Y%m%d")}
        if kind=="TWT84U":
            params["selectType"]="ALLBUT0999"
        try:
            response = request(VARIATION+kind,params=params,timeout=(3,8),allow_redirects=False)
            if response.status_code!=200:
                raise ValueError("TWSE variation response unsuccessful")
            return response.json()
        except (requests.RequestException,ValueError) as error:
            raise ValueError(f"{day} 的證交所漲跌幅資料暫時無法取得。") from error

    with requests.Session() as session:
        request = fetch or session.get
        for day in dates:
            bounds = parse_twse_price_limits(retrieve("TWT84U",day,request),day,symbol)
            provenance = ["TWT84U", day.isoformat(), *(str(price) for price in bounds)]
            if bounds==EXTREME_BOUNDS:
                for delta in range(14):
                    inquiry = day - timedelta(days=delta)
                    if inquiry not in ipo_reports:
                        ipo_reports[inquiry] = retrieve("TWT88U",inquiry,request)
                    effect = _ipo_evidence(ipo_reports[inquiry],inquiry,day,symbol)
                    if effect:
                        bounds = (None,None)
                        provenance.extend(("TWT88U",inquiry.isoformat(),*(value.isoformat() for value in effect)))
                        break
                else:
                    raise ValueError(f"{day} 顯示特殊漲跌幅價位，缺少同標的的無限制佐證。")
            prices.append(bounds)
            evidence.append(provenance)
    validate_price_limits(history, prices)
    fingerprint = sha256(json.dumps([symbol,evidence],separators=(",",":")).encode()).hexdigest()
    return VerifiedDailyBounds(tuple(prices), datetime.now(timezone.utc), fingerprint)
