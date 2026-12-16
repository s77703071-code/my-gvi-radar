"""Read present-day financial statement tables from Taiwan's official feeds."""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import re

import requests

from .official_close import TAIPEI


INCOME = (
    "營業收入","營業利益（損失）","本期淨利（淨損）",
    "淨利（淨損）歸屬於母公司業主","基本每股盈餘（元）",
)
BALANCE = ("資產總計","負債總計","權益總計","歸屬於母公司業主之權益合計","每股參考淨值")
SYMBOL = re.compile(r"[0-9]{4}\.(?:TW|TWO)")
NUMBER = re.compile(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?")


@dataclass(frozen=True)
class StatementSource:
    suffix: str
    kind: str
    url: str
    columns: tuple[str,str,str,str]
    fields: tuple[str,...]


SOURCES = {
    "twse_income": StatementSource("TW","income","https://openapi.twse.com.tw/v1/opendata/t187ap06_L_ci",
        ("公司代號","出表日期","年度","季別"),INCOME),
    "twse_balance": StatementSource("TW","balance","https://openapi.twse.com.tw/v1/opendata/t187ap07_L_ci",
        ("公司代號","出表日期","年度","季別"),BALANCE),
    "tpex_income": StatementSource("TWO","income","https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap06_O_ci",
        ("SecuritiesCompanyCode","Date","Year","Season"),INCOME),
    "tpex_balance": StatementSource("TWO","balance","https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap07_O_ci",
        ("SecuritiesCompanyCode","Date","年度","季別"),BALANCE),
}


@dataclass(frozen=True)
class TaiwanFinancialStatement:
    symbol: str
    dataset: str
    kind: str
    year: int
    quarter: int
    table_date: date
    observed_at: datetime
    source: str
    values: tuple[tuple[str,Decimal | None],...]


def _source_amount(raw):
    if raw is None or raw=="":
        return None
    value = str(raw).strip()
    if not NUMBER.fullmatch(value):
        return None
    try:
        number = Decimal(value.replace(",",""))
    except InvalidOperation:
        return None
    return number if abs(number)<=Decimal("1e20") else None


def read_taiwan_statement(dataset, symbol, rows, observed_at):
    source = dataset if isinstance(dataset, StatementSource) else SOURCES[dataset]
    name = symbol.strip().upper()
    if not SYMBOL.fullmatch(name) or name.rpartition(".")[2]!=source.suffix:
        raise ValueError("財報來源與臺灣股票市場不相符。")
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("財報取得時間須含時區。")
    if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
        raise ValueError("臺灣公開財報格式無法辨識。")
    code_key,date_key,year_key,quarter_key = source.columns
    matches = [row for row in rows if str(row.get(code_key,"")).strip()==name.split(".")[0]]
    if not matches:
        return None
    if len(matches)!=1:
        raise ValueError("同一標的有重複財報紀錄。")
    row = matches[0]
    try:
        stamp, raw_year, raw_quarter = (str(row[key]).strip() for key in (date_key,year_key,quarter_key))
        if (not re.fullmatch(r"[0-9]{7}",stamp) or not re.fullmatch(r"[0-9]{3}",raw_year)
                or raw_quarter not in ("1","2","3","4")):
            raise ValueError()
        table_date = date(int(stamp[:3])+1911,int(stamp[3:5]),int(stamp[5:]))
        year,quarter = int(raw_year)+1911,int(raw_quarter)
        if table_date>observed_at.astimezone(TAIPEI).date() or year>table_date.year:
            raise ValueError()
    except (TypeError,KeyError,ValueError) as error:
        raise ValueError("臺灣財報出表日期或會計期間無法核對。") from error
    values = tuple((label,_source_amount(row.get(label))) for label in source.fields)
    if all(value is None for _,value in values):
        return None
    return TaiwanFinancialStatement(name,dataset if isinstance(dataset, str) else source.suffix,source.kind,year,quarter,table_date,observed_at,source.url,values)


def read_current_taiwan_financials(symbol, *, fetch=requests.get, clock=lambda:datetime.now(timezone.utc)):
    name = symbol.strip().upper()
    if not SYMBOL.fullmatch(name):
        raise ValueError("請輸入上市或上櫃的一般業股票代碼。")
    statements = []
    for dataset,source in SOURCES.items():
        if name.rpartition(".")[2]!=source.suffix:
            continue
        with fetch(source.url,timeout=(5,20),allow_redirects=False,stream=True) as response:
            if response.status_code!=200 or "json" not in response.headers.get("Content-Type","").lower():
                raise ValueError("臺灣公開財報來源目前無法讀取。")
            payload = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                payload.extend(chunk)
                if len(payload)>12000000:
                    raise ValueError("公開財報超過單次查核大小。")
        observation = read_taiwan_statement(dataset,name,json.loads(payload,parse_float=Decimal),clock())
        if observation:
            statements.append(observation)
    return tuple(statements)
