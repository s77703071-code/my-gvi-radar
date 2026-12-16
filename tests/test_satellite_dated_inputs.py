from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from zhengxu.quote_contract import MarketQuote, QuoteKind, QuoteStatus
from zhengxu.satellite_dated_inputs import (
    CashFlowEvidence, DailyOhlc, DatedOhlc, EvidenceState,
    InstitutionalSharesEvidence, Provenance, RoeEvidence, SatelliteDatedInputs,
    verify_satellite_inputs,
)


TZ = ZoneInfo("Asia/Taipei")
DAY = date(2026, 12, 15)
NOW = datetime(2026, 12, 15, 18, tzinfo=TZ)
PUBLISH = datetime(2026, 12, 15, 16, tzinfo=TZ)
SYMBOL = "1815.TWO"
SESSION_DATES = tuple(d.date() for d in pd.bdate_range(end=DAY, periods=21))
D = Decimal


def _provenance(label, *, stamp=PUBLISH, state=EvidenceState.VERIFIED):
    return Provenance(SYMBOL, label, state, stamp)


def _inputs():
    quote = MarketQuote(SYMBOL, "測試正式收盤", QuoteKind.OFFICIAL_CLOSE, QuoteStatus.AVAILABLE,
                       D("97"), DAY, "TWD", PUBLISH + timedelta(minutes=1), published_at=PUBLISH)
    bars = tuple(DailyOhlc(day, D("97"), D("102"), D("92"), D("97")) for day in SESSION_DATES)
    roe = RoeEvidence(_provenance("測試財報"), date(2026, 1, 1), date(2026, 9, 30), D("0"))
    fcf = CashFlowEvidence(_provenance("測試現金流量表"), roe.period_start, roe.period_end, D("0"), "TWD")
    net = tuple(InstitutionalSharesEvidence(_provenance("測試法人"), day, n)
                for day, n in zip(SESSION_DATES[-3:], (-5, 0, 2), strict=True))
    return SatelliteDatedInputs(SYMBOL, DAY, NOW, "TWD", quote,
                                DatedOhlc(_provenance("測試日線"), "TWD", "raw", bars),
                                SESSION_DATES, "獨立測試交易日集合", DAY, roe, fcf, net)


def test_verified_dated_inputs_preserve_reported_zero_and_reuse_atr_window():
    fixture = _inputs()
    checked = verify_satellite_inputs(fixture)
    assert checked.inputs is fixture
    assert checked.inputs.roe.fraction == 0 and checked.inputs.fcf.amount == 0
    assert checked.institutional_series().tolist() == [-5, 0, 2]
    assert checked.grid.as_of == DAY
    assert (checked.grid.lower, checked.grid.upper) == (67.90, 126.10)


def test_blocks_stale_and_wrong_close_basis():
    f = _inputs()
    cases = [
        (replace(f, last_completed_session=DAY + timedelta(days=1)), "可能過期"),
        (replace(f, close=replace(f.close, status=QuoteStatus.LAST_VALID)), "非回退"),
        (replace(f, close=replace(f.close, listing_market="TWSE")), "非回退"),
        (replace(f, close=replace(f.close, kind=QuoteKind.CHART_BAR)), "官方收盤"),
        (replace(f, close=replace(f.close, as_of=DAY - timedelta(days=1))), "官方收盤"),
        (replace(f, close=replace(f.close, price=D("97.01"))), "不一致"),
        (replace(f, close=replace(f.close, published_at=None)), "公布時間"),
        (replace(f, close=replace(f.close, currency="USD")), "同幣別"),
        (replace(f, close=replace(f.close, retrieved_at=NOW + timedelta(minutes=1))), "公布時間"),
    ]
    for fixture, error in cases:
        with pytest.raises(ValueError, match=error):
            verify_satellite_inputs(fixture)


def test_blocks_calendar_gap_mixed_ticker_wrong_prices_and_fallback_history():
    f = _inputs()
    bad_last = replace(f.history.bars[-1], opening=D("191"))
    cases = [
        (replace(f.history, bars=f.history.bars[:5] + f.history.bars[6:]), "交易日集合"),
        (replace(f.history, bars=f.history.bars[:-1] + (bad_last,)), "OHLC"),
        (replace(f.history, adjustment="adjusted"), "非未還原價"),
        (replace(f.history, provenance=replace(f.history.provenance, symbol="1815.TW")), "標的與來源"),
        (replace(f.history, provenance=replace(f.history.provenance, state=EvidenceState.FALLBACK)), "回退"),
        (replace(f.history, provenance=replace(f.history.provenance, published_at=PUBLISH - timedelta(days=1))), "早於"),
    ]
    for history, error in cases:
        with pytest.raises(ValueError, match=error):
            verify_satellite_inputs(replace(f, history=history))
    with pytest.raises(ValueError, match="獨立核對"):
        verify_satellite_inputs(replace(f, calendar_source=""))


def test_unknown_stale_and_post_cutoff_financial_evidence_never_pass():
    f = _inputs()
    with pytest.raises(ValueError, match="未知不是 0"):
        verify_satellite_inputs(replace(f, roe=replace(f.roe, fraction=None)))
    with pytest.raises(ValueError, match="已過期"):
        verify_satellite_inputs(replace(
            f, fcf=replace(f.fcf, period_start=date(2025, 7, 1), period_end=date(2025, 12, 31)),
        ))
    with pytest.raises(ValueError, match="幣別"):
        verify_satellite_inputs(replace(f, fcf=replace(f.fcf, currency="USD")))
    late = replace(f.fcf.provenance, published_at=NOW + timedelta(days=1))
    with pytest.raises(ValueError, match="才公布"):
        verify_satellite_inputs(replace(f, observed_at=NOW + timedelta(days=2), fcf=replace(f.fcf, provenance=late)))
    with pytest.raises(ValueError, match="尚未公布"):
        verify_satellite_inputs(replace(f, fcf=replace(f.fcf, provenance=late)))


def test_missing_institutional_shares_is_not_a_zero_or_a_previous_day():
    f = _inputs()
    last = f.institutions[-1]
    for new in (replace(last, shares=None), replace(last, shares=True),
                replace(last, session=f.institutions[-2].session),
                replace(last, provenance=replace(last.provenance, state=EvidenceState.UNKNOWN))):
        with pytest.raises(ValueError, match="法人"):
            verify_satellite_inputs(replace(f, institutions=f.institutions[:-1] + (new,)))
