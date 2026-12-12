"""Read historical cash-only ex-dividend amounts from the exchange."""

from dataclasses import dataclass
import csv
from datetime import date
from decimal import Decimal
import io
import re
from urllib.parse import urlsplit

import requests

from .backtest_execution import NUMBER


SOURCE = "https://www.twse.com.tw/rwd/zh/exRight/TWT49U"
DETAIL_SOURCE = f"{SOURCE}Detail"
DETAIL_PAGE = "https://www.twse.com.tw/zh/announcement/ex-right/twt49u-detail.html"
FIRST_DAY = date(2003, 5, 5)
FIELDS = (
    "資料日期", "股票代號", "股票名稱", "除權息前收盤價", "除權息參考價", "權值+息值",
    "權/息", "漲停價格", "跌停價格", "開盤競價基準", "減除股利參考價",
)
DETAIL_FIELDS = (
    "股票代號", "股票名稱", "(每股配發現金股利)除息", "(增資配股) 除權",
    "A. 按普通股股東持股比例每千股無償配股", "B. 員工紅利轉增資", "C. (有償) 現金增資",
    "每股認購金額", "a. 公開承銷", "b. 員工認購", " c. 原股東認購", "按股東持股比例每千股認購",
)
ISSUER_FIELDS = ("股票代號", "除權息日", "新股發放日", "每千股無償配股", "畸零股折現每股",
                 "公告來源")


class StockDistributionRequired(ValueError):
    def __init__(self, day):
        self.day = day
        super().__init__(f"{day} 含除權，整張試算僅提供價格結果。")


@dataclass(frozen=True)
class DistributionDetails:
    source: str
    cash_per_share: Decimal
    printed_bonus_per_thousand: Decimal
    paid_subscription_per_thousand: Decimal
    subscription_price: Decimal


@dataclass(frozen=True)
class IssuerStockDividend:
    ex_day: date
    delivery_day: date
    stock_per_thousand: Decimal
    fraction_cash_per_share: Decimal
    source: str

    def entitlement(self, eligible_shares):
        total = self.stock_per_thousand * eligible_shares / 1000
        whole = int(total)
        residual_cash = int((total - whole) * self.fraction_cash_per_share)
        return whole, Decimal(residual_cash)


def read_issuer_stock_dividends(content, symbol, start, through):
    if not content or len(content)>32*1024 or not re.fullmatch(r"[0-9]{4}\.TW",symbol):
        raise ValueError("配股查核檔不可為空或超過 32 KB，且僅支援上市普通股。")
    try:
        rows = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""))
        if rows.fieldnames!=list(ISSUER_FIELDS):
            raise ValueError("配股查核檔欄位不符。")
        records = {}
        for row in rows:
            if set(row)!=set(ISSUER_FIELDS) or any(value is None for value in row.values()):
                raise ValueError("配股查核檔資料列不完整。")
            code, date_text, delivery_text, ratio, face, source = (row[field].strip() for field in ISSUER_FIELDS)
            day, delivery = date.fromisoformat(date_text), date.fromisoformat(delivery_text)
            location = urlsplit(source)
            if (code!=symbol.removesuffix(".TW") or not start<=day<=through or day in records
                    or not day<delivery or not NUMBER.fullmatch(ratio) or not NUMBER.fullmatch(face)
                    or len(source)>400 or location.scheme!="https" or not location.hostname
                    or location.username is not None or location.password is not None
                    or any(char.isspace() or char in "<>[]()\\" for char in source)):
                raise ValueError("配股資料的標的、日期、原值或公告網址無法核對。")
            bonus, fraction = Decimal(ratio.replace(",","")), Decimal(face.replace(",",""))
            if not (0 < bonus <= 10_000 and 0 < fraction <= 1_000):
                raise ValueError("配股率或畸零股折現單價超出可驗證範圍。")
            records[day] = IssuerStockDividend(day,delivery,bonus,fraction,source)
    except (UnicodeDecodeError, csv.Error) as error:
        raise ValueError("配股查核檔須為 UTF-8 CSV。") from error
    if not records:
        raise ValueError("配股查核檔沒有資料。")
    return records


def _roc(day):
    return f"{day.year - 1911:03d}年{day.month:02d}月{day.day:02d}日"


def _date(value):
    match = re.fullmatch(r"([0-9]{3})年([0-9]{2})月([0-9]{2})日", value)
    if not match:
        raise ValueError("證交所的除息日格式無法核對。")
    year, month, day = map(int, match.groups())
    return date(year + 1911, month, day)


def parse_cash_distributions(report, symbol, start, through, *, stock_events=None):
    stock_events = stock_events or {}
    if not isinstance(report, dict):
        raise ValueError("證交所除權息報表格式無法核對。")
    if report.get("stat") == "很抱歉，沒有符合條件的資料!" and report.get("data") in (None, []):
        if stock_events:
            raise ValueError("配股查核檔的除權日無法和證交所報表核對。")
        return {}
    title = f"{_roc(start)} 至 {_roc(through)} 除權除息計算結果表"
    fields = report.get("fields")
    rows = report.get("data")
    if (report.get("stat") != "OK" or report.get("title") != title or not isinstance(fields,list)
            or tuple(fields[:len(FIELDS)]) != FIELDS or not isinstance(rows,list) or not 1 <= len(rows) <= 10000):
        raise ValueError("證交所除權息報表的期間、欄位或筆數無法核對。")
    code = symbol.removesuffix(".TW")
    distributions = {}
    seen = set()
    matched_stocks = set()
    for row in rows:
        if not isinstance(row,list) or len(row)!=len(fields) or not isinstance(row[1],str):
            raise ValueError("證交所除權息明細格式無法核對。")
        if row[1]!=code:
            continue
        if not all(isinstance(row[index],str) for index in (0,5,6)):
            raise ValueError("證交所除權息日期與金額格式無法核對。")
        day = _date(row[0].strip())
        if not start<=day<=through or day in seen:
            raise ValueError("除權息日期不在本次區間，或同日有重複事件。")
        seen.add(day)
        kind = row[6].strip()
        if kind in ("權", "權息"):
            event = stock_events.get(day)
            if event is None:
                raise StockDistributionRequired(day)
            detail = read_twse_distribution_detail(symbol, day)
            if (detail.paid_subscription_per_thousand!=0 or detail.subscription_price!=0
                    or abs(detail.printed_bonus_per_thousand - event.stock_per_thousand)>=1
                    or (kind=="權息")!=(detail.cash_per_share>0)):
                raise ValueError(f"{day} 的配股率、配息或有償增資條件無法核對。")
            matched_stocks.add(day)
            if detail.cash_per_share>0:
                distributions[day] = detail.cash_per_share
            continue
        if kind!="息" or not NUMBER.fullmatch(row[5].strip()):
            raise ValueError(f"{day} 含除權或未能單獨核對現金股息，已停止整張含息試算。")
        amount = Decimal(row[5].strip().replace(",",""))
        if amount<=0:
            raise ValueError(f"{day} 的每股股息尚無有效金額。")
        distributions[day] = amount
    if set(stock_events)!=matched_stocks:
        raise ValueError("配股查核檔的除權日無法和證交所報表核對。")
    return distributions


def read_twse_cash_distributions(symbol, start, through, *, stock_events=None):
    if not re.fullmatch(r"[0-9]{4}\.TW",symbol) or start < FIRST_DAY or through < start:
        raise ValueError("請選擇 2003 年 5 月 5 日起的證交所上市普通股日期。")
    try:
        response = requests.get(SOURCE,timeout=(3,8),allow_redirects=False,params={
            "response":"json","startDate":start.strftime("%Y%m%d"),"endDate":through.strftime("%Y%m%d"),
        })
        if response.status_code!=200:
            raise ValueError("TWSE cash distribution response unsuccessful")
        report = response.json()
    except (requests.RequestException,ValueError) as error:
        raise ValueError("暫時無法取得證交所現金股息。") from error
    return parse_cash_distributions(report,symbol,start,through,stock_events=stock_events)


def _detail_amount(value, suffix):
    number, separator, unit = value.strip().rpartition(" ")
    if not separator or unit!=suffix or not NUMBER.fullmatch(number):
        raise ValueError("證交所配股明細的數值或單位無法核對。")
    return Decimal(number.replace(",", ""))


def read_twse_distribution_detail(symbol, day):
    if not re.fullmatch(r"[0-9]{4}\.TW", symbol) or day < FIRST_DAY:
        raise ValueError("除權息明細查詢範圍無效。")
    code = symbol.removesuffix(".TW")
    stamp = day.strftime("%Y%m%d")
    try:
        response = requests.get(DETAIL_SOURCE, timeout=(3,8), allow_redirects=False,
                                params={"response":"json", "STK_NO":code, "T1":stamp})
        if response.status_code!=200:
            raise ValueError("TWSE distribution detail response unsuccessful")
        report = response.json()
    except (requests.RequestException, ValueError) as error:
        raise ValueError("暫時無法取得證交所配股明細。") from error
    if (not isinstance(report,dict) or report.get("stat")!="ok"
            or report.get("fields")!=list(DETAIL_FIELDS)):
        raise ValueError("證交所配股明細欄位無法核對。")
    rows = report.get("data")
    if not isinstance(rows,list) or len(rows)!=1:
        raise ValueError("未取得單筆可核對的配股明細。")
    row = rows[0]
    if (not isinstance(row,list) or len(row)!=len(DETAIL_FIELDS)
            or not all(isinstance(value,str) for value in row) or row[0].strip()!=code):
        raise ValueError("證交所配股明細的標的無法核對。")
    return DistributionDetails(
        f"{DETAIL_PAGE}?{code},{stamp}",
        _detail_amount(row[2], "元／股"),
        _detail_amount(row[4], "股"),
        _detail_amount(row[11], "股"),
        _detail_amount(row[7], "元／股"),
    )
