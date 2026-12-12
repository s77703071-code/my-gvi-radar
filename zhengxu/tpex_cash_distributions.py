"""Read dated TPEx cash dividend amounts and reconcile the order-history evidence."""

from datetime import date
from decimal import Decimal
import re

import requests

from .backtest_execution import NUMBER
from .tpex_market_sessions import HOST


SOURCE = HOST + "bulletin/exDailyQ"
PAGE = "https://www.tpex.org.tw/zh-tw/announce/market/ex/cal.html"
FIRST_DAY = date(2008,1,2)
FIELDS = (
    "除權息日期","代號","名稱","除權息前收盤價","除權息參考價","權值","息值","權值+息值","權/息",
    "漲停價","跌停價","開始交易基準價","減除股利參考價","現金股利","每仟股無償配股","現金增資股數",
    "現金增資認購價","公開承銷股數","員工認購股數","原股東認購股數","按持股比例仟股認購",
)


def _amount(value):
    if not isinstance(value,str) or not NUMBER.fullmatch(value.strip()):
        raise ValueError("櫃買中心除權息報表的價格或股利金額無法核對。")
    return Decimal(value.strip().replace(",",""))


def parse_tpex_cash_distributions(document, code, first, last):
    stamp = f"{first:%Y%m%d}~{last:%Y%m%d}"
    if (not isinstance(document,dict) or document.get("stat")!="ok" or document.get("date")!=stamp
            or not isinstance(document.get("tables"),list) or len(document["tables"])!=1
            or not isinstance(document["tables"][0],dict)):
        raise ValueError("櫃買中心除權息報表的日期或格式不符。")
    table, = document["tables"]
    rows = table.get("data")
    if (tuple(table.get("fields") or ())!=FIELDS or not isinstance(rows,list) or len(rows)>20000
            or type(table.get("totalCount")) is not int or table["totalCount"]!=len(rows)):
        raise ValueError("櫃買中心除權息報表欄位或筆數不符。")
    distributions = {}
    for row in rows:
        if not isinstance(row,list) or len(row)!=len(FIELDS) or not isinstance(row[1],str):
            raise ValueError("櫃買中心除權息報表日期或代號無法核對。")
        if row[1]!=code:
            continue
        if not isinstance(row[0],str) or not re.fullmatch(r"[0-9]{2,3}/[0-9]{2}/[0-9]{2}",row[0]):
            raise ValueError("櫃買中心除息日期無法辨識。")
        year,month,day = map(int,row[0].split("/"))
        observed = date(year+1911,month,day)
        if not first<=observed<=last or observed in distributions:
            raise ValueError("櫃買中心除息日期超出期間或有重複紀錄。")
        if row[8]!="除息":
            raise ValueError(f"{observed} 有除權或其他股數事件，這次只提供價格試算。")
        rights, interest, total, cash = map(_amount,(row[5],row[6],row[7],row[13]))
        upper,lower = map(_amount,row[9:11])
        if (rights!=0 or not cash>0 or interest!=cash or total!=cash or not 0<lower<upper
                or any(_amount(value)!=0 for value in row[14:])):
            raise ValueError(f"{observed} 未能核對為純現金股息。")
        distributions[observed] = (cash,upper,lower)
    return distributions


def read_tpex_distribution_table(symbol, first, last, *, fetch=None):
    if not re.fullmatch(r"[0-9]{4}\.TWO",symbol) or first<FIRST_DAY or first>last:
        raise ValueError("請選擇 2008 年 1 月 2 日起的上櫃普通股期間以核對現金股息。")
    try:
        reply = (fetch or requests.get)(SOURCE,timeout=(3,8),allow_redirects=False,params={
            "startDate":first.strftime("%Y/%m/%d"),"endDate":last.strftime("%Y/%m/%d"),"response":"json",
        })
        if reply.status_code!=200:
            raise ValueError("TPEx ex-dividend report unsuccessful")
        document = reply.json()
    except (requests.RequestException,ValueError) as error:
        raise ValueError("暫時無法核對櫃買中心現金股息，這次只提供價格試算。") from error
    return parse_tpex_cash_distributions(document,symbol[:-4],first,last)


def read_tpex_cash_distributions(symbol, first, last, history, *, fetch=None):
    distributions = read_tpex_distribution_table(symbol,first,last,fetch=fetch)
    trade_bounds = dict(zip(history.prices.index.date,history.bounds,strict=True))
    vendor = dict(history.vendor_dividends)
    known_days = set(trade_bounds)|set(history.no_trade)
    official_traded = set(distributions)&set(trade_bounds)
    if (not set(distributions)<=known_days or not set(history.dividend_markers)<=set(distributions)
            or official_traded!=vendor.keys()):
        raise ValueError("除息日期與上櫃日線或股息參考來源不一致，這次只提供價格試算。")
    for day in official_traded:
        cash,upper,lower = distributions[day]
        if (upper,lower)!=trade_bounds[day] or abs(vendor[day]-cash)>Decimal("0.000001"):
            raise ValueError(f"{day} 的股息或漲跌停資料互相矛盾，這次只提供價格試算。")
    return {day:details[0] for day,details in distributions.items()}
