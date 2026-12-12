"""Read the historical valuation report for an exact Taiwan market date."""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
import re
from urllib.parse import urlencode

import requests

from .official_close import TAIPEI


TWSE = "https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d"
TPEX = "https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate"
TWSE_PAGE = "https://www.twse.com.tw/zh/trading/historical/bwibbu-day.html"
TPEX_PAGE = "https://www.tpex.org.tw/zh-tw/mainboard/trading/info/daily-pe.html"
FIRST_DAYS = {".TW": date(2005,9,2), ".TWO": date(2007,1,1)}
SYMBOL_RE = re.compile(r"[0-9]{4}\.(?:TW|TWO)")
NUMBER = re.compile(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?")
MISSING = ("", "-", "--", "N/A", "NA")
TWSE_EARLY = ("證券代號","證券名稱","本益比","殖利率(%)","股價淨值比")
TWSE_CURRENT = ("證券代號","證券名稱","收盤價","殖利率(%)","股利年度","本益比","股價淨值比","財報年/季")
TPEX_EARLY = ("股票代號","公司名稱","本益比","每股股利","股利年度","殖利率(%)","股價淨值比")
TPEX_CURRENT = TPEX_EARLY + ("財報年/季",)


@dataclass(frozen=True)
class HistoricalValuation:
    symbol: str
    name: str
    trading_date: date
    source_url: str
    observed_at: datetime
    pe: Decimal | None
    pb: Decimal | None
    dividend_yield_pct: Decimal | None
    close_twd: Decimal | None
    dividend_twd: Decimal | None
    dividend_year: str | None
    filing_quarter: str | None

    def evidence_text(self):
        values = (
            ("本益比",self.pe),("股價淨值比",self.pb),("殖利率（%）",self.dividend_yield_pct),
            ("收盤價（TWD）",self.close_twd),("每股股利（TWD）",self.dividend_twd),
            ("股利年度（原表）",self.dividend_year),("財報年季（原表）",self.filing_quarter),
        )
        detail = "。".join(f"{label} {value if value is not None else '缺資料'}" for label,value in values)
        return (f"{self.symbol} 報表日期 {self.trading_date.isoformat()}。{detail}。"
                f"本次取得 {self.observed_at.isoformat()}。來源 {self.source_url}。")


def _value(raw):
    text = str(raw).strip() if raw is not None else ""
    if text.upper() in MISSING:
        return None
    if not NUMBER.fullmatch(text):
        raise ValueError("估值報表的數字格式無法核對。")
    return Decimal(text.replace(",",""))


def _period(raw, pattern):
    text = str(raw).strip() if raw is not None else ""
    if text.upper() in MISSING or text=="0":
        return None
    if not re.fullmatch(pattern,text):
        raise ValueError("估值報表的財報或股利期間無法核對。")
    return text


def _source_table(report, day, market):
    if not isinstance(report,dict):
        raise ValueError("估值報表不是可核對的資料物件。")
    if market==".TW" and report.get("stat")=="很抱歉，沒有符合條件的資料!" and report.get("total")==0:
        return TWSE_CURRENT, []
    expected_date = day.strftime("%Y%m%d")
    if report.get("date")!=expected_date or report.get("stat") != ("OK" if market==".TW" else "ok"):
        raise ValueError("估值報表未回傳指定日期。")
    if market==".TW":
        source, count_key, allowed = report,"total",(TWSE_EARLY,TWSE_CURRENT)
    else:
        tables = report.get("tables")
        if not isinstance(tables,list) or len(tables)!=1 or not isinstance(tables[0],dict):
            raise ValueError("櫃買中心估值報表缺少表格。")
        source, count_key, allowed = tables[0],"totalCount",(TPEX_EARLY,TPEX_CURRENT)
    fields, rows = source.get("fields"), source.get("data")
    if (not isinstance(fields,list) or tuple(fields) not in allowed or not isinstance(rows,list)
            or not 0 <= len(rows) <= 5000 or source.get(count_key)!=len(rows)
            or any(not isinstance(row,list) or len(row)!=len(fields) or not isinstance(row[0],str) for row in rows)):
        raise ValueError("估值報表的欄位或筆數無法核對。")
    return fields, rows


def parse_historical_valuations(report, day, symbols, *, source_url, observed_at):
    if not symbols:
        raise ValueError("請輸入股票代碼。")
    market = "." + symbols[0].rpartition(".")[2]
    if market not in FIRST_DAYS or any(not SYMBOL_RE.fullmatch(ticker) or not ticker.endswith(market) for ticker in symbols):
        raise ValueError("請查詢同市場的四位數字股票代碼。")
    if observed_at.tzinfo is None or day>observed_at.astimezone(TAIPEI).date():
        raise ValueError("估值報表日期超出本次查核時點。")
    fields, rows = _source_table(report,day,market)
    wanted = {ticker.split(".")[0]:ticker for ticker in symbols}
    results = {}
    for values in rows:
        code, name = values[:2]
        if code not in wanted:
            continue
        ticker = wanted[code]
        if ticker in results or not isinstance(name,str) or not name.strip():
            raise ValueError(f"估值報表中的 {ticker} 有重複紀錄或缺少名稱。")
        row = dict(zip(fields,values,strict=True))
        results[ticker] = HistoricalValuation(
            ticker,name.strip(),day,source_url,observed_at,_value(row["本益比"]),_value(row["股價淨值比"]),
            _value(row["殖利率(%)"]),_value(row.get("收盤價")),_value(row.get("每股股利")),
            _period(row.get("股利年度"),r"[0-9]{2,3}"),_period(row.get("財報年/季"),r"[0-9]{2,3}(?:/|Q)[1-4]"),
        )
    return results


def read_historical_valuations(day, symbols, *, get=None):
    get = get or requests.get
    symbols = tuple(dict.fromkeys(value.strip().upper() for value in symbols))
    if not 1 <= len(symbols) <= 6 or any(not SYMBOL_RE.fullmatch(value) for value in symbols):
        raise ValueError("請輸入 1 至 6 檔股票，上市代碼加 .TW，上櫃加 .TWO。")
    if any(day < FIRST_DAYS["." + symbol.rpartition(".")[2]] for symbol in symbols):
        raise ValueError("所選日期早於本項服務可核對的臺灣報表。")
    if day > datetime.now(TAIPEI).date():
        raise ValueError("所選日期尚未到來。")
    found = {}
    for market in (".TW",".TWO"):
        group = tuple(symbol for symbol in symbols if symbol.endswith(market))
        if not group:
            continue
        endpoint, params = ((TWSE,{"date":day.strftime("%Y%m%d"),"selectType":"ALL","response":"json"})
                            if market==".TW" else (TPEX,{"date":day.strftime("%Y/%m/%d"),"cate":"","response":"json"}))
        try:
            response = get(endpoint,params=params,timeout=(3,8),allow_redirects=False)
            if response.status_code!=200:
                raise ValueError("Unsuccessful valuation report")
            report = response.json()
        except (requests.RequestException,ValueError) as error:
            raise ValueError(f"{day} {market} 的估值報表暫時無法取得。") from error
        found.update(parse_historical_valuations(
            report,day,group,source_url=f"{endpoint}?{urlencode(params)}",observed_at=datetime.now(timezone.utc),
        ))
    return [(ticker,found.get(ticker)) for ticker in symbols]
