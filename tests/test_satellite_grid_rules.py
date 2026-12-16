from datetime import date

import pandas as pd
import pytest

from zhengxu.satellite_grid_rules import evaluate_satellite_lifecycle, suggest_satellite_grid


def _bars(width=1., close=97., periods=21):
    idx = pd.bdate_range(end="2026-12-15", periods=periods)
    return pd.DataFrame({"High": close + width, "Low": close - width, "Close": close}, index=idx)


def test_wider_atr_reduces_exposure_and_opens_spacing():
    tight = suggest_satellite_grid(_bars())
    broad = suggest_satellite_grid(_bars(width=5.))
    assert (broad.lower, broad.upper) == (67.9, 126.1)
    assert broad.atr == 10.
    assert broad.as_of == date(2026, 12, 15)
    assert broad.initial_fraction < tight.initial_fraction
    assert broad.spacing > tight.spacing
    assert broad.levels % 2 == 1


def test_requires_21_complete_daily_bars_never_uses_generic_defaults_or_future_values():
    with pytest.raises(ValueError, match="21 根"):
        suggest_satellite_grid(_bars(periods=20))
    broken = _bars()
    broken.loc[broken.index[5], "High"] = float("nan")
    with pytest.raises(ValueError, match="完整有效"):
        suggest_satellite_grid(broken)
    with pytest.raises(ValueError, match="正值"):
        suggest_satellite_grid(_bars(width=0.))
    bars = _bars()
    expected = suggest_satellite_grid(bars)
    bars.loc[pd.Timestamp("2026-12-16")] = [160., 120., 150.]
    assert suggest_satellite_grid(bars, as_of="2026-12-15") == expected


def test_failed_condition_beats_missing_evidence_and_previous_day_is_not_today():
    bars = _bars()
    bars.loc[bars.index[-1], "Close"] = 66.9
    result = evaluate_satellite_lifecycle(history=bars, lower=67.9, as_of="2026-12-15")
    assert result.status == "失效"
    assert "跌破" in result.alerts[0]
    assert evaluate_satellite_lifecycle(
        history=bars, lower=67.9, as_of="2026-12-16",
    ).status == "僅觀察"


def test_unverified_or_stale_evidence_never_promotes():
    bars = _bars()
    bars.loc[bars.index[-1], "Close"] = 98.
    aligned = pd.Series([4, 3, 0], index=bars.index[-3:])
    common = dict(history=bars, lower=67.9, as_of="2026-12-15", institutional_net=aligned)
    assert evaluate_satellite_lifecycle(**common).status == "僅觀察"
    assert evaluate_satellite_lifecycle(
        **common, fundamental_status="stable", fundamental_as_of="2025-12-15",
    ).status == "僅觀察"
    assert evaluate_satellite_lifecycle(
        **common, fundamental_status="stable", fundamental_as_of="2026-12-16",
    ).status == "僅觀察"
    assert evaluate_satellite_lifecycle(
        **common, fundamental_status="stable", fundamental_as_of="2026-12-10",
    ).status == "可評估升核心"
    assert evaluate_satellite_lifecycle(
        **common, fundamental_status="deteriorating", fundamental_as_of="2026-12-10",
    ).status == "失效"


def test_selling_streak_needs_matching_recent_sessions_and_zero_is_not_selling():
    bars = _bars()
    common = dict(history=bars, lower=67.9, as_of="2026-12-15",
                  fundamental_status="stable", fundamental_as_of="2026-12-10")
    assert evaluate_satellite_lifecycle(
        **common, institutional_net=pd.Series([-1, -2, -3], index=bars.index[-3:]),
    ).status == "失效"
    assert evaluate_satellite_lifecycle(
        **common, institutional_net=pd.Series([-1, 0, -3], index=bars.index[-3:]),
    ).status == "衛星有效"
    assert evaluate_satellite_lifecycle(
        **common, institutional_net=pd.Series([-1, -2, -3], index=bars.index[-4:-1]),
    ).status == "僅觀察"
