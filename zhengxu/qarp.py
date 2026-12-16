"""Shared, provenance-aware inputs for the current (not point-in-time) QARP screen."""

from dataclasses import dataclass
from math import isfinite

import pandas as pd

from .market_source_diagnostics import read_with_source_status


@dataclass(frozen=True)
class Metric:
    value: float | None
    source: str
    period: str | None = None

    def detail(self):
        return f"{self.source}｜資料期間：{self.period or '來源未提供'}"


@dataclass(frozen=True)
class QarpInputs:
    cash_flow: Metric
    market_cap: Metric
    cash_flow_yield: Metric
    peg: Metric
    dividend_yield: Metric

    def screening_detail(self):
        return f"自由現金流收益率：{self.cash_flow_yield.detail()}；PEG：{self.peg.detail()}"


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return value if isfinite(value) else None


def _positive(value):
    value = _number(value)
    return value if value is not None and value > 0 else None


def _dated_row(frame, labels, cutoff):
    if not isinstance(frame, pd.DataFrame):
        return {}
    for label in labels:
        if label not in frame.index:
            continue
        row = frame.loc[label]
        if not isinstance(row, pd.Series):
            continue
        values = {}
        seen = set()
        for raw, v in row.items():
            if isinstance(raw, (int, float)):
                continue
            day = pd.to_datetime(raw, errors="coerce")
            if pd.isna(day):
                continue
            day = day.tz_localize(None).normalize()
            if day > cutoff:
                continue
            if day in seen:
                values.pop(day, None)
                continue
            seen.add(day)
            v = _number(v)
            if v is not None:
                values[day] = v
        if values:
            return values
    return {}


def _cash_flow(company, info, cutoff, report):
    provider = _number(info.get("freeCashflow"))
    if provider is not None:
        return Metric(provider, "Yahoo Finance 自由現金流欄位")
    o_labels = ("Operating Cash Flow", "Total Cash From Operating Activities",
                "Cash Flow From Continuing Operating Activities")
    c_labels = ("Capital Expenditure", "Capital Expenditures")
    f_labels = ("Free Cash Flow",)
    missing = []
    for quarterly, attr, label in (
        (True, "quarterly_cashflow", "同期間近四季"),
        (False, "cashflow", "同期間最新年度"),
    ):
        source = "Yahoo Finance 近四季現金流量表" if quarterly else "Yahoo Finance 年度現金流量表"
        frame, failure = read_with_source_status(lambda: getattr(company, attr, None), source, report)
        if failure:
            missing.append(f"{source}：{failure}")
            continue
        ocf, capex, direct = (_dated_row(frame, labels, cutoff) for labels in (o_labels, c_labels, f_labels))
        values = dict(direct)
        for day in ocf.keys() & capex.keys():
            values.setdefault(day, ocf[day] - abs(capex[day]))
        latest = sorted(values, reverse=True)[:4 if quarterly else 1]
        if quarterly and (len(latest) != 4 or any(
            not 70 <= (a - b).days <= 115 for a, b in zip(latest, latest[1:])
        )):
            missing.append("近四季自由現金流或同季營業現金流／資本支出不齊")
            continue
        if latest:
            return Metric(sum(values[d] for d in latest), f"Yahoo Finance 財報：{label}自由現金流估算",
                          str(latest[0].date()) if len(latest) == 1 else
                          f"{latest[-1]:%Y-%m-%d} 至 {latest[0]:%Y-%m-%d}")
        missing.append("缺同年度自由現金流或營業現金流／資本支出")
    return Metric(None, "；".join(missing))


def _peg(company, info, cutoff, report):
    for field in ("pegRatio", "trailingPegRatio"):
        value = _positive(info.get(field))
        if value is not None:
            return Metric(value, f"Yahoo Finance {field} 欄位")
    pe = _positive(info.get("trailingPE"))
    if pe is None:
        return Metric(None, "無有效正值 PEG；缺正值近四季本益比（trailingPE）")
    # Quote summary earningsGrowth is not verified as full-year growth.
    # Use like-for-like annual EPS periods instead of treating a quarter as an annual rate.
    source = "Yahoo Finance 年度損益表（EPS）"
    statement, failure = read_with_source_status(lambda: getattr(company, "income_stmt", None), source, report)
    if failure:
        return Metric(None, f"無有效正值 PEG；{source}：{failure}")
    eps = _dated_row(statement, ("Diluted EPS", "Basic EPS"), cutoff)
    years = sorted(eps, reverse=True)[:2]
    period = f"{years[1]:%Y-%m-%d} 至 {years[0]:%Y-%m-%d}" if len(years) == 2 else None
    if len(years) != 2 or not 330 <= (years[0] - years[1]).days <= 400:
        return Metric(None, "無有效正值 PEG；缺可比較的連續兩期年度 EPS", period)
    newest, prior = (eps[day] for day in years)
    if prior <= 0 or newest <= prior:
        return Metric(None, "無有效正值 PEG；年度 EPS 沒有可用的正向成長，PEG 不適用", period)
    return Metric(pe / ((newest / prior - 1) * 100),
                  "Yahoo Finance 近四季本益比 ÷ 歷史年度 EPS 成長率（估算，非預測）", period)


def _dividend(company, price, price_day, report):
    price = _positive(price)
    if price is None or price_day is None:
        return Metric(None, "缺有效價格或價格日期，無法計算股利殖利率")
    # A valid dated dividend event can support a positive observed yield.
    # Missing/empty events alone never prove that the company paid zero.
    source = "Yahoo Finance 股利紀錄"
    dividends, failure = read_with_source_status(lambda: company.get_dividends(period="2y"), source, report)
    if failure:
        return Metric(None, f"{source}：{failure}；不能視為零")
    price_day = pd.Timestamp(price_day).tz_localize(None).normalize()
    start = price_day - pd.Timedelta(days=365)
    if isinstance(dividends, pd.Series) and not dividends.empty:
        valid = _dated_row(dividends.to_frame().T, (dividends.name if dividends.name is not None else 0,), price_day)
        known = [(d, v) for d, v in valid.items() if d > start and v > 0]
        if known:
            recent_day = max(d for d, _ in known)
            return Metric(sum(v for _, v in known) / price * 100,
                          f"Yahoo Finance 已取得的近 12 個月現金股利 ÷ 所選行情價格；末筆股利日 {recent_day:%Y-%m-%d}",
                          f"{start:%Y-%m-%d} 至 {price_day:%Y-%m-%d}")
    return Metric(None, "沒有可核對的近 12 個月現金股利紀錄，不能視為零",
                  f"{start:%Y-%m-%d} 至 {price_day:%Y-%m-%d}")


def read_qarp_inputs(company, info, *, cached_market_cap=None, price=None, price_day=None,
                     now=None, include_dividend=False, report_source_issue=None):
    """Return known fields and reasons; optional quote outages do not raise."""
    info = info or {}
    cutoff = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    cutoff = cutoff.tz_localize(None).normalize()
    fcf = _cash_flow(company, info, cutoff, report_source_issue)
    cap = _positive(info.get("marketCap"))
    cap_source = "Yahoo Finance 市值欄位"
    if cap is None:
        cap = _positive(cached_market_cap)
        cap_source = "原市值快取（市值日期未提供）"
    if cap is None and fcf.value is not None:
        source = "Yahoo Finance 快速市值欄位"

        def fast_cap():
            fast = getattr(company, "fast_info", None)
            if fast is None:
                return None
            try:
                return _positive(fast["market_cap"])
            except KeyError:
                return None

        cap, failure = read_with_source_status(fast_cap, source, report_source_issue)
        cap_source = f"{source}：{failure}" if failure else source
    else:
        failure = None
    cap_metric = Metric(cap, cap_source if cap is not None or failure else "缺有效正值市值")
    financial_currency = info.get("financialCurrency")
    quote_currency = info.get("currency")
    if financial_currency and quote_currency and financial_currency != quote_currency:
        yield_pct = Metric(None, "財報幣別與行情幣別不同，未換算故不計算", fcf.period)
    elif fcf.value is None or cap is None:
        gaps = [m.source for m in (fcf, cap_metric) if m.value is None]
        yield_pct = Metric(None, "；".join(gaps), fcf.period)
    else:
        yield_pct = Metric(fcf.value / cap * 100,
                           f"{fcf.source} ÷ {cap_metric.source}", fcf.period)
    peg = _peg(company, info, cutoff, report_source_issue)
    div = _dividend(company, price, price_day, report_source_issue) if include_dividend else Metric(None, "本次未查詢股利")
    return QarpInputs(fcf, cap_metric, yield_pct, peg, div)
