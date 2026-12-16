"""Fail-closed research input contract; callers must verify upstream provenance.

This module does not fetch data, infer missing sessions, calculate order sizes,
or upgrade a cache hit into a current observation. Dates are exchange-local
session labels, not UTC dates. Evidence publication timestamps are absolute.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
import re
from zoneinfo import ZoneInfo

import pandas as pd

from .quote_contract import MarketQuote, QuoteKind, QuoteStatus
from .satellite_grid_rules import SatelliteGridSuggestion, suggest_satellite_grid


class EvidenceState(str, Enum):
    VERIFIED = "verified"
    FALLBACK = "fallback"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Provenance:
    symbol: str
    source: str
    state: EvidenceState
    published_at: datetime | None


@dataclass(frozen=True)
class RoeEvidence:
    provenance: Provenance
    period_start: date
    period_end: date
    fraction: Decimal | None


@dataclass(frozen=True)
class CashFlowEvidence:
    provenance: Provenance
    period_start: date
    period_end: date
    amount: Decimal | None
    currency: str


@dataclass(frozen=True)
class InstitutionalSharesEvidence:
    provenance: Provenance
    session: date
    shares: int | None  # signed aggregate shares, not lots or money


@dataclass(frozen=True)
class DailyOhlc:
    session: date
    opening: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class DatedOhlc:
    provenance: Provenance
    currency: str
    adjustment: str  # raw is the only supported basis with official closes
    bars: tuple[DailyOhlc, ...]


@dataclass(frozen=True)
class SatelliteDatedInputs:
    symbol: str
    as_of: date
    observed_at: datetime
    currency: str
    close: MarketQuote
    history: DatedOhlc
    expected_sessions: tuple[date, ...]
    calendar_source: str
    last_completed_session: date
    roe: RoeEvidence
    fcf: CashFlowEvidence
    institutions: tuple[InstitutionalSharesEvidence, ...]


@dataclass(frozen=True)
class VerifiedSatelliteInputs:
    inputs: SatelliteDatedInputs
    grid: SatelliteGridSuggestion

    def institutional_series(self):
        """The vetted matching sessions, for the isolated lifecycle calculator."""
        return pd.Series(
            [row.shares for row in self.inputs.institutions],
            index=pd.to_datetime([row.session for row in self.inputs.institutions]),
        )


_MARKET = re.compile(r"\d{4,6}\.(?:TW|TWO)")
_TAIPEI = ZoneInfo("Asia/Taipei")
MAX_FINANCIAL_PERIOD_AGE_DAYS = 180
MAX_FINANCIAL_PERIOD_DAYS = 400
MAX_HISTORY_BARS = 260
MIN_HISTORY_BARS = 21
MIN_INSTITUTIONAL_BARS = 3


def _aware(stamp):
    return isinstance(stamp, datetime) and stamp.utcoffset() is not None


def _source(s):
    return isinstance(s, str) and bool(s.strip()) and len(s) <= 200


def _decimal(n):
    return isinstance(n, Decimal) and n.is_finite() and n.copy_abs() <= Decimal("1e15")


def _period_day(day):
    return type(day) is date


def _verify_provenance(p, inputs, label):
    if not isinstance(p, Provenance) or p.symbol != inputs.symbol or not _source(p.source):
        raise ValueError(f"{label}缺可核對的標的與來源")
    if p.state is not EvidenceState.VERIFIED:
        raise ValueError(f"{label}尚未核對，或僅有回退資料")
    if (not _aware(p.published_at) or p.published_at > inputs.observed_at):
        raise ValueError(f"{label}缺時間，或研究時間點尚未公布")
    published_on = p.published_at.astimezone(_TAIPEI).date()
    if published_on > inputs.as_of:
        raise ValueError(f"{label}在研究日晚於當日才公布")
    return published_on


def _verify_financial(item, inputs, label):
    published_on = _verify_provenance(item.provenance, inputs, label)
    start, end = item.period_start, item.period_end
    if (not _period_day(start) or not _period_day(end) or not start <= end <= published_on
            or not 0 <= (end - start).days <= MAX_FINANCIAL_PERIOD_DAYS):
        raise ValueError(f"{label}財報期間缺失或無法核對")
    if not 0 <= (inputs.as_of - end).days <= MAX_FINANCIAL_PERIOD_AGE_DAYS:
        raise ValueError(f"{label}期間已過期，或屬於未來期間")


def verify_satellite_inputs(inputs: SatelliteDatedInputs) -> VerifiedSatelliteInputs:
    """Return typed verified data or raise a display-safe ValueError; never size a position.

    First release accepts only raw, TWD Taiwan stock observations. Analyst
    caller supplies an independently verified complete exchange session list,
    not a list derived from the very price bars being checked. Same-day
    publication requires timestamp proof, not just date equality.
    """
    if (not isinstance(inputs, SatelliteDatedInputs) or not isinstance(inputs.symbol, str)
            or not _MARKET.fullmatch(inputs.symbol) or inputs.currency != "TWD"):
        raise ValueError("只接受已確認台灣市場代碼與新台幣資料")
    if (not _period_day(inputs.as_of) or not _aware(inputs.observed_at)
            or inputs.observed_at.astimezone(_TAIPEI).date() < inputs.as_of):
        raise ValueError("研究日期／時間點未確認")

    quote = inputs.close
    if (not isinstance(quote, MarketQuote) or quote.symbol != inputs.symbol or quote.currency != inputs.currency
            or quote.kind is not QuoteKind.OFFICIAL_CLOSE or quote.status is not QuoteStatus.AVAILABLE
            or quote.market != ("TPEx" if inputs.symbol.endswith(".TWO") else "TWSE")
            or quote.as_of != inputs.as_of or not _source(quote.source)
            or not _decimal(quote.price) or quote.price <= 0):
        raise ValueError("缺同標的、同研究日、同幣別且非回退的官方收盤")
    if (not _aware(quote.published_at) or not _aware(quote.retrieved_at)
            or not quote.published_at <= quote.retrieved_at <= inputs.observed_at
            or quote.published_at.astimezone(_TAIPEI).date() != inputs.as_of):
        raise ValueError("官方收盤公布時間無法核對")

    history, sessions = inputs.history, inputs.expected_sessions
    if (not isinstance(history, DatedOhlc) or history.currency != inputs.currency
            or history.adjustment != "raw" or not isinstance(history.bars, tuple)):
        raise ValueError("日線缺失、幣別不符或非未還原價，不與官方收盤混用")
    price_published_on = _verify_provenance(history.provenance, inputs, "日線")
    if price_published_on < inputs.as_of:
        raise ValueError("日線早於研究日公布")
    if not _period_day(inputs.last_completed_session) or inputs.last_completed_session != inputs.as_of:
        raise ValueError("研究日不是已核對的最近交易日，價格可能過期。")
    if (not _source(inputs.calendar_source) or not isinstance(sessions, tuple)
            or not MIN_HISTORY_BARS <= len(sessions) <= MAX_HISTORY_BARS
            or not all(_period_day(day) for day in sessions)
            or not all(a < b for a, b in zip(sessions, sessions[1:]))
            or sessions[-1] != inputs.as_of):
        raise ValueError("缺完整且獨立核對的交易日集合")
    if (not all(isinstance(bar, DailyOhlc) for bar in history.bars)
            or tuple(bar.session for bar in history.bars) != sessions):
        raise ValueError("日線與交易日集合不一致，不填補或略過缺日")
    values = []
    for bar in history.bars:
        row = (bar.opening, bar.high, bar.low, bar.close)
        if (not all(_decimal(n) and n > 0 for n in row)
                or not bar.low <= min(bar.opening, bar.close)
                or not max(bar.opening, bar.close) <= bar.high):
            raise ValueError("日線有無效或不完整的 OHLC")
        values.append(tuple(float(n) for n in row))
    if history.bars[-1].close != quote.price:
        raise ValueError("日線最新收盤與官方收盤不一致")
    if not isinstance(inputs.roe, RoeEvidence) or not _decimal(inputs.roe.fraction):
        raise ValueError("缺可核對 ROE；未知不是 0")
    _verify_financial(inputs.roe, inputs, "ROE")
    if (not isinstance(inputs.fcf, CashFlowEvidence) or not _decimal(inputs.fcf.amount)
            or inputs.fcf.currency != inputs.currency):
        raise ValueError("缺可核對自由現金流，或幣別不相同")
    _verify_financial(inputs.fcf, inputs, "自由現金流")

    last_sessions = sessions[-MIN_INSTITUTIONAL_BARS:]
    institutions = inputs.institutions
    if (not isinstance(institutions, tuple)
            or not all(isinstance(row, InstitutionalSharesEvidence) for row in institutions)
            or tuple(row.session for row in institutions) != last_sessions):
        raise ValueError("法人淨買賣超缺最近 3 個同一交易日")
    for row in institutions:
        published_on = _verify_provenance(row.provenance, inputs, "法人淨買賣超")
        if published_on < row.session or type(row.shares) is not int or abs(row.shares) > 10**15:
            raise ValueError("缺可核對的法人淨股數；未知不是 0")

    frame = pd.DataFrame(values, index=pd.to_datetime(sessions), columns=["Open", "High", "Low", "Close"])
    return VerifiedSatelliteInputs(inputs, suggest_satellite_grid(frame, as_of=inputs.as_of))
