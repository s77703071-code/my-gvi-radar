"""Published TWSE short-selling flags, without broker availability assumptions."""

from dataclasses import dataclass, replace
from datetime import date, timedelta
import re

import requests

from .backtest_calendar import completed_session_dates
from .taiwan_holidays import read_twse_closures


SOURCE = "https://www.twse.com.tw/rwd/zh/marginTrading/TWT92U"
REPORT = "https://www.twse.com.tw/exchangeReport/TWT92U"
LIMIT_SOURCE = "https://www.twse.com.tw/exchangeReport/TWT93U"
DELIVERY_SOURCE = "https://www.twse.com.tw/exchangeReport/TWT85U"
STOCK = re.compile(r"[0-9]{4}\.TW")
FIELDS = (
    "證券代號", "證券名稱", "暫停融券賣出", "暫停借券賣出",
    "前一交易日收盤價跌停或跌幅達一定比率本日禁止平盤下融券、借券賣出(註)",
)
LIMIT_FIELDS = ("代號","名稱","前日餘額","賣出","買進","現券","今日餘額","次一營業日限額",
                "前日餘額","當日賣出","當日還券","當日調整","當日餘額","次一營業日可限額","備註")
DELIVERY_FIELDS = ("證券代號","證券名稱","分盤集合競價(以**表示)")
SHARES = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)")


@dataclass(frozen=True)
class BorrowMarketLimit:
    report_day: date
    trade_day: date
    shares: int
    source: str


@dataclass(frozen=True)
class AlteredTrading:
    day: date
    full_delivery: bool
    periodic_auction: bool
    source: str


@dataclass(frozen=True)
class ShortSaleStatus:
    symbol: str
    day: date
    source: str
    margin_suspended: bool | None
    borrow_sale_suspended: bool | None
    below_reference_restricted: bool | None
    market_limit: BorrowMarketLimit | None = None
    trading_method: AlteredTrading | None = None

    @property
    def listed(self):
        return self.margin_suspended is not None


def parse_twse_short_status(report, symbol, day):
    stamp = day.strftime("%Y%m%d")
    title = f"{day.year-1911:03d}年{day.month:02d}月{day.day:02d}日 平盤下得融(借)券賣出之證券名單"
    if (not STOCK.fullmatch(symbol) or not isinstance(report,dict)
            or report.get("stat")!="OK" or report.get("date")!=stamp or report.get("title")!=title
            or report.get("fields")!=list(FIELDS) or not isinstance(report.get("data"),list)):
        raise ValueError("證交所融券與借券報表的日期或欄位無法核對。")
    rows = report["data"]
    if not rows:
        raise ValueError("證交所當日沒有可核對的融券與借券報表。")
    code, matched = symbol.removesuffix(".TW"), None
    for row in rows:
        if not isinstance(row,list) or len(row)!=len(FIELDS) or not isinstance(row[0],str):
            raise ValueError("證交所融券與借券報表明細格式改變。")
        if row[0].strip()!=code:
            continue
        if (matched is not None or not all(isinstance(flag,str) and flag.strip() in ("","*") for flag in row[2:])):
            raise ValueError("標的的融券或借券旗標有重複或未知值。")
        matched = tuple(flag.strip()=="*" for flag in row[2:])
    source = f"{REPORT}?response=html&date={stamp}"
    return ShortSaleStatus(symbol,day,source,*(matched if matched is not None else (None,None,None)))


def _read_report(source,day,error_message):
    try:
        response = requests.get(source, params={"response":"json","date":day.strftime("%Y%m%d")},
                                timeout=(3,8), allow_redirects=False)
        if response.status_code!=200:
            raise ValueError("TWSE report unsuccessful")
        return response.json()
    except (requests.RequestException, ValueError) as error:
        raise ValueError(error_message) from error


def read_twse_short_status(symbol, day):
    if not STOCK.fullmatch(symbol):
        raise ValueError("目前僅提供證交所上市股票的融券與借券狀態。")
    return parse_twse_short_status(_read_report(SOURCE,day,"暫時無法讀取證交所融券與借券報表。"),symbol,day)


def parse_twse_borrow_market_limit(report,symbol,report_day,trade_day):
    stamp = report_day.strftime("%Y%m%d")
    title = f"{report_day.year-1911:03d}年{report_day.month:02d}月{report_day.day:02d}日 信用額度總量管制餘額表"
    if (not STOCK.fullmatch(symbol) or report_day>=trade_day or not isinstance(report,dict)
            or report.get("stat")!="OK" or report.get("date")!=stamp or report.get("title")!=title
            or report.get("hints")!="單位：股" or report.get("fields")!=list(LIMIT_FIELDS)
            or not isinstance(report.get("data"),list) or len(report["data"])!=report.get("total")):
        raise ValueError("證交所次一營業日借券限額的日期、單位或欄位無法核對。")
    code = symbol.removesuffix(".TW")
    rows = []
    for row in report["data"]:
        if not isinstance(row,list) or len(row)!=len(LIMIT_FIELDS) or not isinstance(row[0],str):
            raise ValueError("證交所信用額度報表明細格式改變。")
        if row[0].strip()==code:
            rows.append(row)
    if len(rows)!=1 or not isinstance(rows[0][13],str) or not SHARES.fullmatch(rows[0][13].strip()):
        raise ValueError("未取得可核對的公布借券賣出上限。")
    shares = int(rows[0][13].strip().replace(",",""))
    return BorrowMarketLimit(report_day,trade_day,shares,f"{LIMIT_SOURCE}?response=html&date={stamp}")


def parse_twse_altered_trading(report,symbol,day):
    stamp = day.strftime("%Y%m%d")
    title = f"{day.year-1911:03d}年{day.month:02d}月{day.day:02d}日 變更交易"
    if (not STOCK.fullmatch(symbol) or not isinstance(report,dict) or report.get("stat")!="OK"
            or report.get("date")!=stamp or report.get("title")!=title or report.get("fields")!=list(DELIVERY_FIELDS)
            or not isinstance(report.get("data"),list) or len(report["data"])!=report.get("total")):
        raise ValueError("證交所變更交易名單的日期、欄位或筆數無法核對。")
    code = symbol.removesuffix(".TW")
    flag = None
    for row in report["data"]:
        if (not isinstance(row,list) or len(row)!=len(DELIVERY_FIELDS)
                or not all(isinstance(item,str) for item in row)):
            raise ValueError("證交所變更交易名單格式改變。")
        if row[0].strip()==code:
            if flag is not None or row[2].strip() not in ("","**"):
                raise ValueError("變更交易標的重複或出現未知的分盤標記。")
            flag = row[2].strip()
    return AlteredTrading(day,flag is not None,flag=="**",f"{DELIVERY_SOURCE}?response=html&date={stamp}")


def read_twse_replay_short_status(symbol,day):
    status = read_twse_short_status(symbol,day)
    try:
        changes = _read_report(DELIVERY_SOURCE,day,"暫時無法讀取證交所變更交易名單。")
        status = replace(status,trading_method=parse_twse_altered_trading(changes,symbol,day))
    except ValueError:
        return status
    if status.trading_method.full_delivery or not status.listed or status.borrow_sale_suspended:
        return status
    try:
        begin = day - timedelta(days=14)
        closed, _ = read_twse_closures(begin,day)
        sessions = completed_session_dates(begin,day,"XTAI",closed_dates=closed)
        if len(sessions)<2 or sessions[-1].date()!=day:
            return status
        report_day = sessions[-2].date()
        report = _read_report(LIMIT_SOURCE,report_day,"暫時無法讀取證交所次一營業日借券限額。")
        cap = parse_twse_borrow_market_limit(report,symbol,report_day,day)
    except ValueError:
        return status
    return replace(status,market_limit=cap)
