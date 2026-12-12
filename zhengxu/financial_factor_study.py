"""Read source-dated financial snapshots for point-in-time research."""

from bisect import bisect_left
import csv
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from io import StringIO
from math import isfinite
from urllib.parse import urlsplit

import pandas as pd

from .asset_state import ledger_number
from .radar_factor_study import compare_factor_tracks
from .radars import RADAR_THRESHOLDS, calculate_fcf_yield, calculate_gvi


FINANCIAL_FIELDS = ("symbol","currency","available_at","source_url","book_value","roe","free_cash_flow","market_cap","peg")


@dataclass(frozen=True)
class Filing:
    available_at: datetime
    source: str
    figures: tuple


def read_financial_csv(raw, pool, currency):
    if not raw or len(raw)>500_000:
        raise ValueError("財務 CSV 須小於 500 KB 並包含資料。")
    try:
        table = csv.DictReader(StringIO(raw.decode("utf-8-sig")),strict=True)
        if tuple(table.fieldnames or ()) != FINANCIAL_FIELDS:
            raise ValueError("財務 CSV 欄位或順序不符。")
        snapshots = {symbol:{} for symbol in pool}
        for index,row in enumerate(table,2):
            if index>5001 or None in row or any(value is None for value in row.values()):
                raise ValueError(f"CSV 第 {index} 列欄位數錯誤或超出上限。")
            symbol = row["symbol"].strip().upper()
            if symbol not in snapshots:
                continue
            if row["currency"].strip() != currency:
                raise ValueError(f"CSV 第 {index} 列幣別與研究市場不符。")
            try:
                stamp = datetime.fromisoformat(row["available_at"].strip())
                source = urlsplit(row["source_url"].strip())
                if (stamp.tzinfo is None or source.scheme!="https" or not source.hostname
                        or source.username or source.password):
                    raise ValueError()
                stamp = stamp.astimezone(timezone.utc)
            except ValueError as error:
                raise ValueError(f"CSV 第 {index} 列須有含時區的公開時間及 HTTPS 來源網址。") from error
            if stamp in snapshots[symbol]:
                raise ValueError(f"CSV 第 {index} 列公開時間與同標的其他紀錄重複。")
            figures = []
            for name in FINANCIAL_FIELDS[4:]:
                value = row[name].strip()
                number = ledger_number(value) if value else None
                if value and (number is None or abs(number)>10**20):
                    raise ValueError(f"CSV 第 {index} 列 {name} 格式無效。")
                figures.append(float(number) if number is not None else None)
            snapshots[symbol][stamp] = Filing(stamp,source.geturl(),tuple(figures))
    except (UnicodeDecodeError,csv.Error) as error:
        raise ValueError("請匯入格式正確的 UTF-8 CSV。") from error
    return {symbol:tuple(value for _,value in sorted(items.items())) for symbol,items in snapshots.items()}


def _signal(filing, factor, raw_price):
    book,roe,fcf,market_cap,peg = filing.figures
    if factor=="GVI":
        if not raw_price or not isfinite(raw_price) or raw_price<=0 or book is None or book<=0 or roe is None:
            return None
        return calculate_gvi(raw_price,book,roe) >= RADAR_THRESHOLDS["gvi"]
    if factor=="QARP":
        yield_pct = calculate_fcf_yield(fcf,market_cap)
        if yield_pct is None or peg is None:
            return None
        return yield_pct>=RADAR_THRESHOLDS["fcf"] and peg<=RADAR_THRESHOLDS["peg"]
    raise ValueError("未知的財務因子。")


def compare_financial_factor(closes,raw_closes,snapshots,factor,zone,max_age,costs):
    if type(max_age) is not int or not 1<=max_age<=1095:
        raise ValueError("可接受資料最長天數須為 1 至 1095 天。")
    if factor not in ("GVI","QARP") or len(closes.columns)<2 or len(closes)<31:
        raise ValueError("財務比較至少需要兩檔標的及 31 筆共同日線。")
    if factor=="GVI" and (raw_closes is None or not closes.index.equals(raw_closes.index)
                         or not closes.columns.equals(raw_closes.columns)):
        raise ValueError("GVI 需要同標的、同日的未調整價格。")

    stamps = {symbol:[item.available_at for item in snapshots.get(symbol,())] for symbol in closes.columns}
    rows, evidence = [], []
    for index,decision_day in enumerate(closes.index[:-1]):
        cutoff = datetime.combine(decision_day.date(),time.min,zone)
        checks, sources = {}, []
        for symbol in closes.columns:
            pos = bisect_left(stamps[symbol],cutoff)-1
            filing = snapshots[symbol][pos] if pos>=0 else None
            if filing is None or cutoff-filing.available_at>timedelta(days=max_age):
                break
            eligible = _signal(filing,factor,raw_closes[symbol].iloc[index] if factor=="GVI" else None)
            if eligible is None:
                break
            checks[symbol] = eligible
            sources.append((symbol,filing.available_at,filing.source))
        rows.append(checks if len(checks)==len(closes.columns) else None)
        evidence.append(sources)

    longest = (0,0)
    beginning = 0
    for index,row in enumerate(rows):
        if row is None:
            beginning = index+1
        elif index+1-beginning > longest[1]-longest[0]:
            longest = (beginning,index+1)
    start,stop = longest
    if stop-start<30:
        raise ValueError("沒有至少 30 筆連續且全股票池可查核的財務時點，暫停比較。")
    evaluated = closes.iloc[start+1:stop+1]
    target = pd.DataFrame(rows[start:stop],index=evaluated.index,columns=evaluated.columns)
    used = sorted({item for day in evidence[start:stop] for item in day})
    return compare_factor_tracks(evaluated,target,costs),target,used
