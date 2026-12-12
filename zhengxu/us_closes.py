"""Use the primary listing market's official closing trade on the US tape."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import os
import re
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo

import requests


NEW_YORK = ZoneInfo("America/New_York")
TICKER = re.compile(r"[A-Z]{1,6}(?:\.[A-Z])?")
API = "https://api.massive.com"
MARKETS = {"XNAS": "Nasdaq", "XNYS": "NYSE"}
MARKET_CENTER_OFFICIAL_CLOSE = 15
PUBLICATION_WINDOW = timedelta(minutes=5)
PAGE_LIMIT = 12
EPOCH = datetime(1970,1,1,tzinfo=timezone.utc)


class UsCloseMissing(ValueError):
    pass


@dataclass(frozen=True)
class UsClose:
    symbol: str
    trading_day: date
    market: str
    price: Decimal
    sip_ns: int
    retrieved_at: datetime

    @property
    def reported_at(self):
        return EPOCH + timedelta(microseconds=self.sip_ns // 1000)


def normalize_symbol(value):
    symbol = value.strip().upper().replace("-", ".")
    if not TICKER.fullmatch(symbol):
        raise ValueError("未支援的美股代碼")
    return symbol


@lru_cache(maxsize=4)
def _calendar(year):
    import exchange_calendars as calendars

    return calendars.get_calendar("XNYS", start=f"{year-1}-01-01", end=f"{year+1}-12-31")


def recent_sessions(observed):
    if observed.tzinfo is None:
        raise ValueError("收盤查詢需要時區")
    today = observed.astimezone(NEW_YORK).date()
    schedule = _calendar(today.year).schedule
    rows = schedule.loc[(today - timedelta(days=14)).isoformat():today.isoformat(), "close"]
    return [(day.date(), close.to_pydatetime()) for day, close in reversed(list(rows.items()))
            if close <= observed]


def configured_key():
    return os.environ.get("GVI_MASSIVE_OFFICIAL_CLOSE_KEY", "").strip()


def _ns(stamp):
    delta = stamp - EPOCH
    return ((delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds) * 1000


class MassiveCloseClient:
    def __init__(self, key, get=requests.get):
        if not isinstance(key, str) or not key or len(key)>256 or re.search(r"\s", key):
            raise ValueError("尚未設定具權限的美股正式收盤來源")
        self._headers = {"Authorization": f"Bearer {key}"}
        self._get = get
        self._exchanges = None

    def _request(self, path, params=None, *, missing=False):
        response = self._get(API + path, params=params, headers=self._headers,
                             timeout=(3,6), allow_redirects=False)
        if response.status_code == 404 and missing:
            raise UsCloseMissing("此交易日查無掛牌紀錄")
        if response.status_code in (401,403):
            raise ValueError("目前來源授權無法讀取美股正式收盤資料")
        if response.status_code == 429:
            raise ValueError("來源暫時限制請求次數")
        if response.status_code != 200:
            raise ValueError("美股正式收盤來源暫時無法取得")
        payload = response.json(parse_float=Decimal)
        if not isinstance(payload,dict) or payload.get("status") != "OK":
            raise ValueError("美股正式收盤來源狀態未確認")
        return payload

    def _exchange(self, symbol, trading_day):
        item = self._request(f"/v3/reference/tickers/{symbol}", {"date":trading_day.isoformat()},
                             missing=True).get("results")
        if (not isinstance(item,dict) or item.get("ticker") != symbol or item.get("market") != "stocks"
                or item.get("locale") != "us" or item.get("currency_name") != "usd"
                or item.get("active") is not True):
            raise UsCloseMissing("此交易日無可核對的美元掛牌標的")
        market = item.get("primary_exchange")
        if market not in MARKETS:
            raise UsCloseMissing("目前正式收盤支援 Nasdaq 與 NYSE 掛牌標的")
        if self._exchanges is None:
            rows = self._request("/v3/reference/exchanges", {"asset_class":"stocks","locale":"us"}).get("results")
            if not isinstance(rows,list):
                raise ValueError("無法核對美股交易所代碼")
            self._exchanges = rows
        matches = [row.get("id") for row in self._exchanges if isinstance(row,dict)
                   and row.get("mic") == market and row.get("type") == "exchange"
                   and row.get("asset_class") == "stocks" and row.get("locale") == "us"]
        if len(matches) != 1 or type(matches[0]) is not int:
            raise ValueError("無法核對美股交易所代碼")
        return market, matches[0]

    def _trades(self, symbol, start, stop):
        path = f"/v3/trades/{symbol}"
        params = {"timestamp.gte": str(start), "timestamp.lt": str(stop),
                  "limit": 10000, "sort":"timestamp", "order":"asc"}
        cursors = set()
        for _ in range(PAGE_LIMIT):
            result = self._request(path,params)
            trades = result.get("results", [])
            if not isinstance(trades,list) or len(trades)>10000:
                raise ValueError("美股成交資料格式已變更")
            yield from trades
            next_page = result.get("next_url")
            if next_page is None:
                return
            if not isinstance(next_page,str):
                raise ValueError("美股成交分頁格式已變更")
            target = urlsplit(next_page)
            values = parse_qsl(target.query, keep_blank_values=True)
            if (target.scheme != "https" or target.netloc != "api.massive.com" or target.path != path
                    or target.fragment or len(values) != 1 or values[0][0] != "cursor"
                    or not re.fullmatch(r"[A-Za-z0-9_=+/.-]{1,4096}", values[0][1])
                    or values[0][1] in cursors):
                raise ValueError("無法核對美股成交分頁")
            cursors.add(values[0][1])
            params = {"cursor":values[0][1]}
        raise ValueError("交易資料範圍未讀完，本次未確認正式收盤價")

    def read_session(self, symbol, observed, session):
        symbol = normalize_symbol(symbol)
        trading_day, close = session
        if close.tzinfo is None or observed.tzinfo is None or close>observed or trading_day!=close.astimezone(NEW_YORK).date():
            raise ValueError("此交易日尚未收盤")
        market, exchange_id = self._exchange(symbol,trading_day)
        start = _ns(close)
        stop = min(_ns(close + PUBLICATION_WINDOW), _ns(observed) + 1)
        observations = []
        for row in self._trades(symbol,start,stop):
            if not isinstance(row,dict):
                raise ValueError("美股成交資料格式已變更")
            conditions = row.get("conditions",[])
            if not isinstance(conditions,list):
                raise ValueError("美股成交標記格式已變更")
            if MARKET_CENTER_OFFICIAL_CLOSE not in conditions or row.get("exchange") != exchange_id:
                continue
            at = row.get("sip_timestamp")
            if type(at) is not int or not start<=at<stop:
                raise ValueError("正式收盤標記時間超出交易日資料範圍")
            if row.get("correction",0) != 0:
                raise ValueError("正式收盤標記包含修訂，尚待核對")
            try:
                price = Decimal(str(row.get("price")))
            except InvalidOperation:
                raise ValueError("正式收盤價格式已變更") from None
            if not price.is_finite() or not 0<price<10**12 or price.as_tuple().exponent < -8:
                raise ValueError("正式收盤價格式已變更")
            observations.append((price,at))
        if not observations:
            raise UsCloseMissing("該交易日尚無可核對的正式收盤標記")
        if len({price for price,_ in observations}) != 1:
            raise ValueError("同一交易日的正式收盤標記未一致")
        price, at = min(observations,key=lambda item:item[1])
        return UsClose(symbol,trading_day,market,price,at,observed)
