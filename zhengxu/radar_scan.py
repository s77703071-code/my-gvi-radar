"""Evaluate the existing three-radar rules from observed market and company data."""

from collections.abc import Mapping
from dataclasses import dataclass

import pandas as pd

from .dividend import _finite_number
from .qarp import read_qarp_inputs
from .market_source_diagnostics import read_with_source_status
from .market_data import legacy_gvi_inputs, parse_roe, read_market_snapshot
from .radar_research import RadarEvidence, capture_radar
from .radar_risk import evaluate_radar_risk
from .radars import calculate_gvi, calculate_momentum
from .storage import CACHE_TTL
from .taiwan_radar_book import TaiwanRadarBooks


@dataclass(frozen=True)
class RadarScan:
    history: pd.DataFrame
    price: float | None
    price_basis: str
    evidence: RadarEvidence
    sources: dict[str, str]


def scan_radar_symbol(symbol, timeframe, history, company, chosen, *, now=None):
    """Run the same evaluation with a fresh company snapshot and no local database."""
    info = _company_info(company)
    market = read_market_snapshot(symbol, stock=company, info=info)
    return evaluate_radar_scan(symbol,timeframe,history,market,company,chosen,info=info,now=now, official_books=TaiwanRadarBooks() if chosen[0] else None)


def _company_info(company, report_source_issue=None):
    source = "Yahoo Finance 公司資料"
    info, failure = read_with_source_status(lambda: company.info, source, report_source_issue)
    if isinstance(info, Mapping):
        return info
    if failure is None and info is not None and report_source_issue is not None:
        report_source_issue(source, "回應格式不符")
    return {}


def evaluate_radar_scan(symbol, timeframe, history, row, company, chosen, *, info=None, now=None, report_source_issue=None, official_books=None):
    if not isinstance(history.index, pd.DatetimeIndex) or history.empty:
        history = pd.DataFrame(columns=["Close","Volume"], index=pd.DatetimeIndex([]))
    if isinstance(history.columns, pd.MultiIndex):
        history = history.droplevel(list(range(1, history.columns.nlevels)), axis="columns")
    if history.index.tz is not None:
        history = history.tz_localize(None)
    bars = history.dropna(subset=["Close", "Volume"]).copy()
    closes = pd.to_numeric(bars["Close"], errors="coerce").dropna()
    known_price = _finite_number(closes.iloc[-1] if not closes.empty else row.get("close"))
    price = known_price if known_price is not None and known_price > 0 else None
    info = _company_info(company, report_source_issue) if info is None else info
    bad_book, bad_roe = legacy_gvi_inputs(row.get("bv_source"), row.get("roe_source"))
    bv_source = row.get("bv_source")
    roe_source = row.get("roe_source")
    taiwan = symbol.endswith((".TW", ".TWO"))
    if taiwan:
        bad_book = bad_book or bv_source == "TWSE/TPEx 同資料日收盤與 PB 估算值"
        bad_roe = bad_roe or roe_source == "TWSE/TPEx 同資料日 PB/PE代理值"
    book = None if bad_book else _finite_number(row.get("book_value"))
    book_source = bv_source if book is not None and book > 0 and isinstance(bv_source, str) else ""
    if book is None or book <= 0:
        book = _finite_number(info.get("bookValue"))
        if book is not None and book > 0:
            book_source = "Yahoo Finance 公司資料（財報期間未提供）"
        elif taiwan and official_books is not None:
            book, book_source = official_books.read(
                symbol, closes.index[-1].date() if len(closes) else None, report_source_issue
            )
    roe = None if bad_roe else parse_roe(row.get("roe"))
    roe_source = roe_source if roe is not None and isinstance(roe_source, str) else ""
    if roe is None:
        roe = parse_roe(info.get("returnOnEquity"))
        if roe is not None:
            roe_source = "Yahoo Finance 公司資料"
    gvi = calculate_gvi(price, book, roe) if price is not None and book and book > 0 and roe is not None else None
    momentum = calculate_momentum(price, closes) if price is not None else None
    previous = calculate_momentum(float(closes.iloc[-2]), closes.iloc[:-1]) if len(closes) > 50 else None

    cutoff = pd.Timestamp(now, unit="s", tz="UTC") if now is not None else None
    qarp = read_qarp_inputs(company, info, cached_market_cap=row.get("mcap"), now=cutoff,
                            report_source_issue=report_source_issue)
    fcf, fcf_source = qarp.cash_flow.value, qarp.cash_flow.detail()
    yield_pct, peg = qarp.cash_flow_yield.value, qarp.peg.value
    findings = evaluate_radar_risk(
        history, timeframe=timeframe, cache_updated=row.get("updated_at"), cache_ttl=CACHE_TTL,
        roe=roe, roe_source=roe_source, free_cash_flow=fcf, fcf_source=fcf_source,
        gvi=gvi, momentum=momentum, fcf_yield=yield_pct, peg=peg, now=now,
    )
    dates = f"{closes.index[-1]:%Y-%m-%d %H:%M}" if len(closes) else "待核對"
    price_basis = f"週期結束日 {closes.index[-1]:%Y-%m-%d}" if len(closes) else "快取價格（週期資料不足）"
    if price is None:
        price_basis = "缺有效價格"
    evidence = capture_radar(symbol,timeframe,dates,chosen,(gvi,momentum,yield_pct,peg),findings,previous)
    return RadarScan(bars,price,price_basis,evidence,{
        "book_value": book_source,
        "roe": roe_source if isinstance(roe_source, str) else "",
        "gvi": "、".join(label for label, missing in (
            ("缺有效股價", price is None), (f"缺正值每股淨值（{book_source or 'Yahoo Finance 未提供有效值'}）", book is None or book <= 0),
            ("缺有效 ROE（不使用 P/B ÷ P/E 代理）" if taiwan else "缺有效 ROE", roe is None),
            ("舊版估值欄位需重新查核", (bad_book and book is None) or (bad_roe and roe is None)),
        ) if missing),
        "free_cash_flow": fcf_source,
        "peg": qarp.peg.detail(),
        "qarp": qarp.screening_detail(),
    })
