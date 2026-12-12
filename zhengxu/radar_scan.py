"""Evaluate the existing three-radar rules from observed market and company data."""

from dataclasses import dataclass

import pandas as pd

from .dividend import _finite_number, _free_cash_flow_from_statements, _peg_from_company_data
from .market_data import parse_roe, read_market_snapshot
from .radar_research import RadarEvidence, capture_radar
from .radar_risk import evaluate_radar_risk
from .radars import calculate_fcf_yield, calculate_gvi, calculate_momentum
from .storage import CACHE_TTL


@dataclass(frozen=True)
class RadarScan:
    history: pd.DataFrame
    price: float | None
    price_basis: str
    evidence: RadarEvidence
    sources: dict[str, str]


def scan_radar_symbol(symbol, timeframe, history, company, chosen, *, now=None):
    """Run the same evaluation with a fresh company snapshot and no local database."""
    info = getattr(company, "info", None) or {}
    market = read_market_snapshot(symbol, stock=company, info=info)
    return evaluate_radar_scan(symbol,timeframe,history,market,company,chosen,info=info,now=now)


def evaluate_radar_scan(symbol, timeframe, history, row, company, chosen, *, info=None, now=None):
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
    book = _finite_number(row.get("book_value"))
    roe = parse_roe(row.get("roe"))
    gvi = calculate_gvi(price, book, roe) if price is not None and book and book > 0 and roe is not None else None
    momentum = calculate_momentum(price, closes) if price is not None else None
    previous = calculate_momentum(float(closes.iloc[-2]), closes.iloc[:-1]) if len(closes) > 50 else None

    info = (getattr(company, "info", None) or {}) if info is None else info
    fcf = _finite_number(info.get("freeCashflow"))
    fcf_source = "yfinance 公司資料欄位"
    if fcf is None:
        fcf, fcf_source = _free_cash_flow_from_statements(company)
    cap = _finite_number(info.get("marketCap")) or _finite_number(row.get("mcap"))
    yield_pct = calculate_fcf_yield(fcf, cap)
    peg, peg_source = _peg_from_company_data(info)
    roe_source = row.get("roe_source") or ""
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
        "book_value": row.get("bv_source") if isinstance(row.get("bv_source"), str) else "",
        "roe": roe_source if isinstance(roe_source, str) else "",
        "free_cash_flow": fcf_source,
        "peg": peg_source,
    })
