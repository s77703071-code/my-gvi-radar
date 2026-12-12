"""Classify grid research conditions from evidence known before each session."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .asset_state import ledger_number


GRID_MARKET_RULE_VERSION = "1"
MARKET_REGIMES = ("uptrend", "downtrend", "range", "transition", "high_volatility", "extreme", "undetermined")
MARKET_DECISION_REASONS = {
    "included_regime": "本次研究設定涵蓋此市場狀態。",
    "excluded_regime": "此市場狀態超出本次選定的研究範圍。",
    "missing_history": "缺少完整的前期收盤資料。",
    "unclear_direction": "長短期信號尚未形成設定中的方向組合。",
    "missing_structure": "缺少可核對的結構證據。",
    "structure_veto": "已核對的結構證據顯示本次不適用。",
}


@dataclass(frozen=True)
class GridMarketPolicy:
    short_window: int
    long_window: int
    short_move_pct: float
    long_move_pct: float
    high_annual_volatility_pct: float
    extreme_annual_volatility_pct: float
    extreme_daily_move_pct: float
    eligible_regimes: frozenset[str]


def _check_policy(policy):
    movements = tuple(ledger_number(value) for value in (
        policy.short_move_pct, policy.long_move_pct, policy.high_annual_volatility_pct,
        policy.extreme_annual_volatility_pct, policy.extreme_daily_move_pct,
    ))
    if (type(policy.short_window) is not int or type(policy.long_window) is not int
            or not 5 <= policy.short_window < policy.long_window <= 252
            or any(value is None or value <= 0 for value in movements)
            or movements[2] >= movements[3] or movements[4] >= 100
            or not policy.eligible_regimes or not policy.eligible_regimes <= set(MARKET_REGIMES[:-1])):
        raise ValueError("請確認市場辨識觀察期、報酬幅度、波動門檻與可研究的市場狀態。")
    return (float(value) for value in movements)


def _direction(move, threshold):
    return pd.Series(np.select([move.ge(threshold), move.le(-threshold)], [1, -1], default=0),
                     index=move.index)


def classify_grid_market(close, policy, *, structure_evidence=None):
    """Return regime and eligibility for each session using completed earlier closes.

    Structure evidence is an optional dated boolean from a separate verified source.
    It may restrict eligibility, while the market classification keeps its own inputs.
    """
    short_limit, long_limit, high, extreme, single = _check_policy(policy)
    index = close.index if isinstance(close, pd.Series) else None
    if (not isinstance(index, pd.DatetimeIndex) or index.tz is not None or not index.equals(index.normalize())
            or index.hasnans or not index.is_monotonic_increasing or not index.is_unique):
        raise ValueError("市場收盤需有依序且唯一的交易日。")
    prices = pd.to_numeric(close, errors="coerce").astype(float)
    prices = prices.where(prices.gt(0) & np.isfinite(prices))
    changes = prices.pct_change(fill_method=None)
    short = prices.pct_change(policy.short_window, fill_method=None).shift(1) * 100
    long = prices.pct_change(policy.long_window, fill_method=None).shift(1) * 100
    realized = changes.rolling(policy.short_window).std(ddof=1).shift(1) * (252 ** 0.5) * 100
    last = changes.shift(1) * 100
    available = changes.rolling(policy.long_window).count().shift(1).eq(policy.long_window)
    rising = _direction(short, short_limit)
    trend = _direction(long, long_limit)
    evidence = pd.DataFrame({
        "observed_through": pd.Series(index, index=index).shift(1),
        "short_move_pct": short.where(available),
        "long_move_pct": long.where(available),
        "annual_volatility_pct": realized.where(available),
        "latest_move_pct": last.where(available),
        "regime": "undetermined",
        "status": "insufficient_evidence",
    }, index=index)
    for label, applies in (
        ("range", rising.eq(0) & trend.eq(0)),
        ("uptrend", rising.eq(1) & trend.eq(1)),
        ("downtrend", rising.eq(-1) & trend.eq(-1)),
        ("transition", (rising * trend).eq(-1)),
        ("high_volatility", realized.ge(high)),
        ("extreme", realized.ge(extreme) | last.abs().ge(single)),
    ):
        evidence.loc[available & applies, "regime"] = label
    recognized = evidence["regime"].ne("undetermined")
    evidence.loc[recognized, "status"] = "grid_unsuitable"
    eligible = evidence["regime"].isin(policy.eligible_regimes)
    evidence.loc[eligible, "status"] = "eligible_for_research"

    if structure_evidence is not None:
        if (not isinstance(structure_evidence, pd.Series) or not structure_evidence.index.equals(index)
                or not pd.api.types.is_bool_dtype(structure_evidence.dtype)):
            raise ValueError("結構證據須為同一交易日索引的布林判定。")
        known_structure = structure_evidence.astype("boolean").shift(1)
        evidence.loc[eligible & known_structure.isna(), "status"] = "insufficient_evidence"
        evidence.loc[eligible & known_structure.eq(False).fillna(False), "status"] = "grid_unsuitable"
    return evidence
