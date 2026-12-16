"""Check completed TPEx market and instrument sessions against dated reports."""

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from hashlib import sha256
import json
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from .backtest_calendar import match_session_dates
from .taiwan_closes import TAIWAN_TICKER
from .twse_market_sessions import MonthEvidence


HOST = "https://www.tpex.org.tw/www/zh-tw/"
MARKET = "indexInfo/inx"
STOCK = "afterTrading/tradingStock"
TAIPEI = ZoneInfo("Asia/Taipei")
MARKET_FIELDS = ["日期","開市","最高","最低","收市","漲/跌"]
STOCK_FIELDS = ["日 期","成交張數","成交仟元","開盤","最高","最低","收盤","漲跌","筆數"]
NUMBER = re.compile(r"(?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+)(?:\.[0-9]+)?")


@dataclass(frozen=True)
class TpexCoverage:
    sessions: int
    reports: tuple[MonthEvidence, ...]


@dataclass(frozen=True)
class TpexMonthEvidence(MonthEvidence):
    closes: tuple[Decimal, ...] = ()


def _table(report, month, code):
    stamp = month.strftime("%Y%m%d")
    if (not isinstance(report,dict) or report.get("stat")!="ok" or report.get("date")!=stamp
            or not isinstance(report.get("tables"),list) or len(report["tables"])!=1
            or not isinstance(report["tables"][0],dict)):
        raise ValueError("櫃買中心報表月份或格式無法核對。")
    table = report["tables"][0]
    rows = table.get("data")
    if (not isinstance(rows,list) or type(table.get("totalCount")) is not int
            or len(rows)!=table["totalCount"] or len(rows)>31):
        raise ValueError("櫃買中心報表筆數無法核對。")
    if code is None:
        year = month.year-1911
        roc_months = {f"{year:02d}/{month.month:02d}",f"{year:03d}/{month.month:02d}"}
        if (table.get("title")!="櫃買指數(月查詢)" or table.get("date") not in roc_months
                or table.get("fields")!=MARKET_FIELDS):
            raise ValueError("櫃買指數報表的欄位或月份無法核對。")
    else:
        fields = table.get("fields")
        if (report.get("code")!=code or table.get("date")!=stamp or table.get("title")!="個股日成交資訊"
                or fields not in (STOCK_FIELDS, STOCK_FIELDS[:1]+["成交仟股"]+STOCK_FIELDS[2:])):
            raise ValueError("上櫃個股報表的標的、欄位或月份無法核對。")
    return rows


def _verified_close(row, code):
    if code is not None:
        counts = (row[1],row[8])
        if any(not NUMBER.fullmatch(value) for value in counts):
            raise ValueError("上櫃個股的成交量或筆數無法核對。")
        if any(Decimal(value.replace(",",""))==0 for value in counts):
            return None
    prices = row[1:5] if code is None else row[3:7]
    if any(not NUMBER.fullmatch(value) for value in prices):
        raise ValueError("櫃買中心的開高低收格式無法核對。")
    opened,highest,lowest,closed = (Decimal(value.replace(",","")) for value in prices)
    if not 0 < lowest <= min(opened,closed) or highest < max(opened,closed):
        raise ValueError("櫃買中心的開高低收數值無法核對。")
    return closed


def parse_tpex_month(report, month, code=None):
    rows = _table(report,month,code)
    days = []
    closes = []
    previous = None
    for row in rows:
        if (not isinstance(row,list) or len(row)!=(6 if code is None else 9)
                or not all(isinstance(value,str) for value in row)):
            raise ValueError("櫃買中心日資料欄位無法核對。")
        raw = row[0].strip()
        if not re.fullmatch(r"\d{4}/\d{2}/\d{2}" if code is None else r"\d{1,3}/\d{2}/\d{2}",raw):
            raise ValueError("櫃買中心交易日期格式無法核對。")
        year,number,day = (int(value) for value in raw.split("/"))
        current = date(year if code is None else year + 1911,number,day)
        if current.replace(day=1)!=month or (previous is not None and current<=previous):
            raise ValueError("櫃買中心交易日期重複、倒序或跨月。")
        previous = current
        close = _verified_close(row,code)
        if close is not None:
            days.append(current)
            if code is None:
                closes.append(close)
    canonical = json.dumps(report["tables"][0],sort_keys=True,ensure_ascii=False,separators=(",",":")).encode("utf-8")
    route = MARKET if code is None else STOCK
    query = {"date":month.strftime("%Y/%m/%d")}
    if code is not None:
        query["code"] = code
    return TpexMonthEvidence(month,tuple(days),f"{HOST}{route}?{urlencode(query)}",sha256(canonical).hexdigest(),
                             tuple(closes))


def read_tpex_month(month, code=None):
    route = MARKET if code is None else STOCK
    query = {"date":month.strftime("%Y/%m/%d")}
    if code is not None:
        query["code"] = code
    label = f"櫃買中心 {month:%Y-%m} 月的{code or '市場'}交易日無法核對"
    try:
        response = requests.get(HOST+route,params=query,timeout=(3,8),allow_redirects=False)
    except requests.RequestException as error:
        raise ValueError(f"{label}：連線逾時或中斷。") from error
    if response.status_code != 200:
        raise ValueError(f"{label}：HTTP {response.status_code}。")
    try:
        report = response.json()
    except ValueError as error:
        raise ValueError(f"{label}：來源沒有回傳 JSON 報表。") from error
    try:
        return parse_tpex_month(report,month,code)
    except ValueError as error:
        raise ValueError(f"{label}：{error}") from error


def _completed_months(start,end,observed_at):
    if start>end:
        raise ValueError("請核對上櫃日線的起訖日。")
    observed = pd.Timestamp(observed_at or datetime.now(TAIPEI))
    if observed.tzinfo is None:
        raise ValueError("行情核對時間缺少時區。")
    local = observed.tz_convert(TAIPEI)
    if end>local.date() or (end==local.date() and local.time()<time(13,33)):
        raise ValueError("指定期間含尚未正式收盤的日期。")
    return tuple(period.start_time.date() for period in pd.period_range(start,end,freq="M"))


def read_tpex_index(start,end,*,observed_at=None,read_month=read_tpex_month):
    """Read the official close series over the entire selected horizon."""
    days, closes = [], []
    reports = tuple(read_month(month) for month in _completed_months(start,end,observed_at))
    for report in reports:
        for day,close in zip(report.days,report.closes,strict=True):
            if start<=day<=end:
                days.append(day)
                closes.append(float(close))
    if not days:
        raise ValueError("指定期間沒有可核對的櫃買交易日。")
    return pd.Series(closes,index=pd.DatetimeIndex(days),name="Close"), reports


def check_tpex_daily_sessions(index, symbol, start, end, *, observed_at=None, read_month=read_tpex_month):
    if not isinstance(symbol,str) or not symbol.endswith(".TWO") or not TAIWAN_TICKER.fullmatch(symbol):
        raise ValueError("請提供可核對的上櫃代碼。")
    reports, market, traded = [], [], []
    for month in _completed_months(start,end,observed_at):
        index_report = read_month(month)
        stock_report = read_month(month,symbol[:-4])
        reports.extend((index_report,stock_report))
        market.extend(day for day in index_report.days if start<=day<=end)
        traded.extend(day for day in stock_report.days if start<=day<=end)
    if not market:
        raise ValueError("指定期間沒有可核對的櫃買交易日。")
    missing = set(market).difference(traded)
    extra = set(traded).difference(market)
    if missing or extra:
        dates = "、".join(day.isoformat() for day in sorted(missing | extra)[:5])
        raise ValueError(f"個股報表與櫃買市場交易日不一致（{dates}）。請核對停牌、無成交或改掛牌市場。")
    sessions = match_session_dates(index,pd.DatetimeIndex(market))
    return TpexCoverage(sessions,tuple(reports))
