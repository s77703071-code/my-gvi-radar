"""Classify direct stock positions and measure sector exposure from saved valuations."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import re

import streamlit as st
import yfinance as yf
from yfinance.exceptions import YFException

from .asset_exposure import ExposureGroup
from .asset_state import Valuation


SOURCE = "Yahoo Finance 公司分類"
SECTORS = {
    "basic-materials": "原物料", "communication-services": "通訊服務", "consumer-cyclical": "非必需消費",
    "consumer-defensive": "必需消費", "energy": "能源", "financial-services": "金融服務",
    "healthcare": "醫療保健", "industrials": "工業", "real-estate": "不動產",
    "technology": "科技", "utilities": "公用事業",
}
UNKNOWN = "產業待核對"
FUNDS = "基金／ETF，未穿透"
OTHER = "其他標的，未納入直接持股"
DEMO_SECTORS = {"AAPL": "科技"}


@dataclass(frozen=True)
class Classification:
    group: str
    sector: str | None
    fetched_at: datetime


@dataclass(frozen=True)
class SectorExposure:
    sectors: tuple[ExposureGroup, ...]
    other: tuple[ExposureGroup, ...]
    denominator: Decimal | None

    def share(self, group):
        value = group.valuation.subtotal
        return None if self.denominator is None or value is None else value / self.denominator


def classify_public_security(symbol, currency):
    """Check the returned ticker, currency and security kind before using a sector."""
    try:
        row = yf.Ticker(symbol).get_info()
    except (YFException, AttributeError, OSError, RuntimeError, ValueError, TypeError, KeyError):
        return None
    if not isinstance(row, dict) or row.get("symbol") != symbol or row.get("currency") != currency:
        return None
    stamp = datetime.now(timezone.utc)
    kind = row.get("quoteType")
    if kind in ("ETF", "MUTUALFUND"):
        return Classification(FUNDS, None, stamp)
    if kind in ("INDEX", "CRYPTOCURRENCY", "CURRENCY", "FUTURE", "OPTION", "BOND"):
        return Classification(OTHER, None, stamp)
    key = row.get("sectorKey")
    if kind != "EQUITY" or not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z-]{1,44}", key):
        return None
    provided = row.get("sector")
    if not isinstance(provided, str) or not 1 <= len(provided.strip()) <= 90:
        return None
    return Classification("直接持股", SECTORS.get(key, provided.strip()), stamp)


def build_sector_exposure(rows, assets, classifications, symbol_of):
    buckets = defaultdict(list)
    for row, value in zip(rows, assets.positions, strict=True):
        if row.get("asset_type") != "股票":
            continue
        entry = classifications.get((symbol_of(row), row.get("currency")))
        if entry is None:
            buckets[(False, UNKNOWN)].append(value)
        elif entry.sector is None:
            buckets[(False, entry.group)].append(value)
        else:
            buckets[(True, entry.sector)].append(value)

    grouped = {True: [], False: []}
    with localcontext() as context:
        context.prec = 96
        for (is_sector, label), values in buckets.items():
            known = [value for value in values if value is not None]
            amount = sum(known, Decimal(0)) if known else None
            grouped[is_sector].append(ExposureGroup(label, Valuation(amount, len(known), len(values))))
    for groups in grouped.values():
        groups.sort(key=lambda group: (group.valuation.subtotal is None,
                                       -(group.valuation.subtotal or Decimal(0)), group.label))
    total = assets.total
    return SectorExposure(tuple(grouped[True]), tuple(grouped[False]),
                          total.subtotal if not total.incomplete and total.subtotal else None)


def _refresh_classifications(symbols, previous):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda pair: classify_public_security(*pair), symbols))
    records, stale = {}, {}
    for pair, record in zip(symbols, results, strict=True):
        if record is not None:
            records[pair] = record
        elif pair in previous:
            records[pair] = previous[pair]
            stale[pair] = True
    return records, stale


def render_sector_exposure(rows, assets, *, key, demo, symbol_of):
    if not any(row.get("asset_type") == "股票" for row in rows):
        return
    st.markdown("##### 股票產業集中度")
    symbols = tuple(sorted({
        (symbol, row["currency"]) for row in rows if (symbol := symbol_of(row)) is not None
    }))
    state_key = f"{key}_sector_state"
    saved, stale = st.session_state.get(state_key, ({}, {}))
    records = {pair: saved[pair] for pair in symbols if pair in saved}
    if demo:
        stamp = datetime(2026, 11, 19, tzinfo=timezone.utc)
        records = {pair: Classification("直接持股", DEMO_SECTORS[pair[0]], stamp)
                   for pair in symbols if pair[0] in DEMO_SECTORS}
        st.caption("固定示範分類，估值使用示範帳本。")
    else:
        st.caption("匯入公開分類時只查詢股票代碼。估值沿用帳本，各基金及 ETF 保留在獨立列。")
        if symbols and st.button("查詢公開產業分類", key=f"{key}_sector_fetch"):
            with st.spinner("正在查詢公開標的資料…"):
                records, stale = _refresh_classifications(symbols, records)
            st.session_state[state_key] = (records, stale)

    result = build_sector_exposure(rows, assets, records, symbol_of)
    table = []
    for group in (*result.sectors, *result.other):
        value, weight = group.valuation.subtotal, result.share(group)
        table.append({
            "分類": group.label,
            "已估值小計（TWD）": f"NT$ {value:,.2f}" if value is not None else "資料不足",
            "占組合總市值": f"{weight:.2%}" if weight is not None else "—",
            "已估值持倉": f"{group.valuation.priced}／{group.valuation.count}",
        })
    st.dataframe(table, hide_index=True, width="stretch")
    if result.other:
        st.caption("產業比重只反映已分類的直接持股。待查及未穿透部位另外列示。")
    if result.denominator is None:
        st.caption("組合整體缺估值或總額為零，因此暫無組合比重。")
    if not demo and records:
        st.dataframe([{
            "標的": symbol, "分類": record.sector or record.group,
            "來源": SOURCE, "擷取時間（UTC）": record.fetched_at.strftime("%Y-%m-%d %H:%M"),
            "狀態": "沿用最後有效分類" if stale.get((symbol, currency)) else "已取得",
        } for (symbol, currency), record in sorted(records.items())], hide_index=True, width="stretch")
