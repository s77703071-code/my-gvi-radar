"""Read dated public TPEx restrictions for the historical replay display."""

from dataclasses import dataclass
from datetime import date
import re
from urllib.parse import urlencode

import requests

from .taiwan_short_status import ShortSaleStatus
from .tpex_market_sessions import HOST


SOURCE = HOST + "margin/mark"
TRADING_STATUS = HOST + "afterTrading/chtm"
TRADING_CHANGES = HOST + "trading/cmode"
OTC_STOCK = re.compile(r"[0-9]{4}\.TWO")
TITLE = "平盤下得融(借)券賣出之證券名單"
CORE_FIELDS = ("證券代號","證券名稱","暫停融券賣出","暫停借券賣出")
PRICE_FIELDS = ("前一交易日收盤價跌停本日禁止平盤下融(借)券賣出","本日禁止平盤下融(借)券賣出")
FIRST_MONTH = date(2013,9,1)
TRADING_TITLE = "變更交易、分盤交易、管理股票與停止交易資訊"
TRADING_FIELDS = (
    "證券代號","證券名稱","變更交易","分盤交易","屬管理股票","分盤或管理股票撮合循環時間(分鐘)",
    "停止交易","財務資訊重點專區","公告連結","財務重點專區連結",
)


@dataclass(frozen=True)
class TpexTradingStatus:
    changed: bool
    periodic: bool
    managed: bool
    stopped: bool
    source: str


def _daily_table(report, symbol, day, title):
    calendar_day = day.strftime("%Y%m%d")
    printed_day = f"{day.year-1911:03d}/{day.month:02d}/{day.day:02d}"
    if (not OTC_STOCK.fullmatch(symbol) or not isinstance(report,dict)
            or report.get("stat")!="ok" or report.get("date")!=calendar_day
            or not isinstance(report.get("tables"),list) or len(report["tables"])!=1
            or not isinstance(report["tables"][0],dict)):
        raise ValueError("櫃買中心報表的日期或格式無法核對。")
    table, = report["tables"]
    fields, rows = table.get("fields"), table.get("data")
    if (table.get("date")!=printed_day or table.get("title")!=title
            or not isinstance(fields,list) or not isinstance(rows,list) or len(rows)>4000
            or type(table.get("totalCount")) is not int or table["totalCount"]!=len(rows)):
        raise ValueError("櫃買中心報表的欄位或筆數無法核對。")
    if not rows or rows == [[printed_day.replace("/","")]]:
        raise ValueError("櫃買中心在這個日期沒有可核對的報表明細。")
    return fields, rows


def _report_url(base, day):
    return f"{base}?{urlencode({'date':day.strftime('%Y/%m/%d'),'response':'html'})}"


def tpex_trading_change_report(day):
    stamp = day.strftime("%Y/%m/%d")
    return f"{TRADING_CHANGES}?{urlencode({'startDate':stamp,'endDate':stamp,'response':'html'})}"


def parse_tpex_short_status(report, symbol, day):
    fields, rows = _daily_table(report,symbol,day,TITLE)
    if len(fields)!=5 or tuple(fields[:4])!=CORE_FIELDS or fields[4] not in PRICE_FIELDS:
        raise ValueError("櫃買中心放空限制報表的欄位無法核對。")
    code = symbol.removesuffix(".TWO")
    matches = []
    for row in rows:
        if not isinstance(row,list) or len(row)!=len(fields) or not all(isinstance(item,str) for item in row):
            raise ValueError("櫃買中心放空限制報表明細格式改變。")
        if row[0].strip()==code:
            matches.append(tuple(item.strip() for item in row[2:]))
    if len(matches)>1 or any(flag not in ("","*") for item in matches for flag in item):
        raise ValueError("上櫃標的有重複紀錄或無法辨識的放空限制旗標。")
    flags = tuple(flag=="*" for flag in matches[0]) if matches else (None,None,None)
    return ShortSaleStatus(symbol,day,_report_url(SOURCE,day),*flags)


def parse_tpex_trading_status(report, symbol, day):
    fields, rows = _daily_table(report,symbol,day,TRADING_TITLE)
    if tuple(fields) != TRADING_FIELDS:
        raise ValueError("櫃買中心變更交易報表的欄位無法核對。")
    code = symbol.removesuffix(".TWO")
    found = None
    for row in rows:
        if not isinstance(row,list) or len(row)!=len(fields) or not all(isinstance(item,str) for item in row):
            raise ValueError("櫃買中心變更交易報表明細格式改變。")
        if row[0].strip()!=code:
            continue
        flags = tuple(row[index].strip() for index in (2,3,4,6))
        if found is not None or any(flag not in ("","Y","Ｙ") for flag in flags):
            raise ValueError("上櫃標的的變更交易旗標無法核對。")
        found = tuple(bool(flag) for flag in flags)
    return TpexTradingStatus(*(found or (False,)*4),_report_url(TRADING_STATUS,day))


def _read_report(base, symbol, day):
    if not OTC_STOCK.fullmatch(symbol) or day<FIRST_MONTH:
        raise ValueError("櫃買中心放空限制只支援 2013 年 9 月起的上櫃股票歷史日期。")
    try:
        response = requests.get(base,params={"date":day.strftime("%Y/%m/%d"),"response":"json"},
                                timeout=(3,8),allow_redirects=False)
        if response.status_code!=200:
            raise ValueError("TPEx report unavailable")
        return response.json()
    except (requests.RequestException,ValueError) as error:
        raise ValueError("暫時無法讀取櫃買中心報表。") from error


def read_tpex_short_status(symbol, day):
    return parse_tpex_short_status(_read_report(SOURCE,symbol,day),symbol,day)


def read_tpex_trading_status(symbol, day):
    return parse_tpex_trading_status(_read_report(TRADING_STATUS,symbol,day),symbol,day)
