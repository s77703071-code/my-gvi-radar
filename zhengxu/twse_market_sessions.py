"""Validate Taiwan Stock Exchange session dates from its market-wide traded volumes."""

from dataclasses import asdict, dataclass
from datetime import date, datetime
from hashlib import sha256
import json
import re
from zoneinfo import ZoneInfo

import requests


SOURCE = "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK"
TAIPEI = ZoneInfo("Asia/Taipei")
FIRST_MONTH = date(1990,1,1)
FIELDS = ("日期","成交股數","成交金額","成交筆數","發行量加權股價指數","漲跌點數")
VOLUME = re.compile(r"(?:[1-9][0-9]*|[1-9][0-9]{0,2}(?:,[0-9]{3})+)")
ROC_DATE = re.compile(r"([0-9]{1,3})/([0-9]{2})/([0-9]{2})")


@dataclass(frozen=True)
class MonthEvidence:
    month: date
    days: tuple[date, ...]
    source: str
    sha256: str


@dataclass(frozen=True)
class SessionEvidence:
    day_from: date
    day_through: date
    sessions: tuple[date, ...]
    reports: tuple[MonthEvidence, ...]

    def database_payload(self):
        return json.loads(json.dumps(asdict(self),default=str))


def parse_twse_market_sessions(report,month):
    stamp = month.strftime("%Y%m%d")
    title = f"{month.year-1911:02d}年{month.month:02d}月市場成交資訊"
    if (month.day!=1 or month<FIRST_MONTH or not isinstance(report,dict) or report.get("stat")!="OK"
            or report.get("date")!=stamp or report.get("title")!=title or report.get("hints")!="單位：元、股"
            or report.get("fields")!=list(FIELDS) or not isinstance(report.get("data"),list)
            or not 1<=len(report["data"])<=31):
        raise ValueError("證交所市場成交的月份或欄位無法核對。")
    sessions = []
    for row in report["data"]:
        if (not isinstance(row,list) or len(row)!=len(FIELDS) or not all(isinstance(value,str) for value in row)
                or not all(VOLUME.fullmatch(value.strip()) for value in row[1:4])):
            raise ValueError("證交所成交股數或筆數無法核對。")
        match = ROC_DATE.fullmatch(row[0].strip())
        if match is None:
            raise ValueError("證交所交易日格式無法核對。")
        year,number,day = (int(value) for value in match.groups())
        trading_day = date(year+1911,number,day)
        if trading_day.replace(day=1)!=month or (sessions and trading_day<=sessions[-1]):
            raise ValueError("證交所市場成交日期重複、倒序或跨月。")
        sessions.append(trading_day)
    canonical = json.dumps({key:report[key] for key in ("date","fields","data")},ensure_ascii=False,
                           separators=(",",":")).encode()
    return MonthEvidence(month,tuple(sessions),f"{SOURCE}?date={stamp}&response=html",sha256(canonical).hexdigest())


def read_twse_market_sessions(start,through,*,now=None):
    observed = now or datetime.now(TAIPEI)
    if observed.utcoffset() is None or not FIRST_MONTH<=start<=through<observed.astimezone(TAIPEI).date():
        raise ValueError("交易日覆蓋只支援已過去的證交所市場日期。")
    month = start.replace(day=1)
    reports = []
    while month<=through:
        try:
            response = requests.get(SOURCE,params={"date":month.strftime("%Y%m%d"),"response":"json"},
                                    timeout=(3,8),allow_redirects=False)
            if response.status_code!=200:
                raise ValueError("TWSE daily market report unsuccessful")
            reports.append(parse_twse_market_sessions(response.json(),month))
        except (ValueError,requests.RequestException) as error:
            raise ValueError(f"證交所 {month:%Y-%m} 月實際交易日無法核對。") from error
        month = date(month.year+(month.month==12),month.month%12+1,1)
    sessions = tuple(day for report in reports for day in report.days if start<=day<=through)
    return SessionEvidence(start,through,sessions,tuple(reports))
