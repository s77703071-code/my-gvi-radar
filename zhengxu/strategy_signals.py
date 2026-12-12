"""Close-confirmed moving-average conditions shared by backtests and monitoring."""

from dataclasses import dataclass

import numpy as np
import pandas as pd


def moving_average_crossed(fast_before, slow_before, fast_now, slow_now, direction):
    """Accept scalar or vector inputs so each consumer uses the same boundary."""
    valid = np.isfinite(fast_before) & np.isfinite(slow_before) & np.isfinite(fast_now) & np.isfinite(slow_now)
    if direction=="golden":
        return valid & (fast_before<=slow_before) & (fast_now>slow_now)
    if direction=="death":
        return valid & (fast_before>=slow_before) & (fast_now<slow_now)
    raise ValueError("direction must be 'golden' or 'death'")


@dataclass(frozen=True)
class MovingAverageSignal:
    fast_period: int
    slow_period: int
    fast_before: float
    slow_before: float
    fast_now: float
    slow_now: float
    direction: str | None


def latest_moving_average_signal(closes, fast, slow):
    """Return the latest confirmed condition, or None when recent evidence is incomplete."""
    if type(fast) is not int or type(slow) is not int or not 1<=fast<slow<=240:
        raise ValueError("均線根數需介於 1 到 240，快線須短於慢線。")
    if len(closes)<=slow:
        return None
    series = pd.to_numeric(closes,errors="coerce")
    required = series.iloc[-(slow+1):].to_numpy(dtype=float,na_value=np.nan)
    if not np.isfinite(required).all() or (required<=0).any():
        return None
    fast_series = series.rolling(fast).mean()
    slow_series = series.rolling(slow).mean()
    levels = tuple(float(value) for value in (
        fast_series.iloc[-2],slow_series.iloc[-2],fast_series.iloc[-1],slow_series.iloc[-1],
    ))
    direction = next((name for name in ("golden","death") if moving_average_crossed(*levels,name)),None)
    return MovingAverageSignal(fast,slow,*levels,direction)
