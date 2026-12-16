"""Research-only satellite grid suggestions and dated lifecycle evidence."""

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from .grid import recommend_dynamic_grid


@dataclass(frozen=True)
class SatelliteGridSuggestion:
    lower: float
    upper: float
    levels: int
    spacing: float
    initial_fraction: float
    atr: float
    atr_fraction: float
    as_of: date


@dataclass(frozen=True)
class SatelliteLifecycle:
    status: str
    alerts: tuple[str, ...]
    as_of: date


def _day(value) -> pd.Timestamp:
    day = pd.Timestamp(value)
    if pd.isna(day):
        raise ValueError("沒有可核對的研究日期。")
    # Date labels are exchange session dates, not UTC instants.
    return day.tz_localize(None).normalize()


def _dated(frame, as_of):
    if not isinstance(frame.index, pd.DatetimeIndex):
        raise ValueError("需有可核對的市場交易日。")
    frame = frame.copy()
    frame.index = frame.index.tz_localize(None).normalize()
    frame = frame.loc[frame.index.notna()]
    frame = frame.loc[frame.index <= as_of].sort_index()
    if frame.index.has_duplicates:
        raise ValueError("同一天有重複資料，請核對來源。")
    return frame


def _daily(history, as_of, cols):
    if (not isinstance(history, pd.DataFrame) or not set(cols).issubset(history.columns)
            or history.columns.has_duplicates):
        raise ValueError("缺可核對的日線價格欄位。")
    frame = _dated(history.loc[:, cols], as_of)
    if frame.empty or frame.index[-1] != as_of:
        raise ValueError("缺本次研究日的交易日線。")
    return frame.apply(pd.to_numeric, errors="coerce")


def suggest_satellite_grid(history, *, as_of=None):
    """Use the existing dynamic grid's ATR range; never use its generic fallback."""
    if as_of is None:
        if (not isinstance(history, pd.DataFrame) or history.empty
                or not isinstance(history.index, pd.DatetimeIndex)):
            raise ValueError("缺可核對的日線價格欄位。")
        as_of = history.index.max()
    session = _day(as_of)
    recent = _daily(history, session, ["High", "Low", "Close"]).tail(21)
    if (len(recent) < 21 or not np.isfinite(recent).to_numpy().all()
            or (recent <= 0).to_numpy().any()
            or ((recent.Low > recent.Close) | (recent.High < recent.Close)).any()):
        raise ValueError("缺 21 根完整有效日線，無法核對最近 20 日真實波幅。")
    previous = recent.Close.shift(1)
    tr = pd.concat([recent.High - recent.Low, (recent.High - previous).abs(),
                    (recent.Low - previous).abs()], axis=1).max(axis=1)
    atr = float(tr.iloc[-20:].mean())
    price = float(recent.Close.iloc[-1])
    if not np.isfinite(atr) or atr <= 0:
        raise ValueError("未取得正值的 20 日真實波幅，不使用通用區間。")
    atr_fraction = atr / price
    lower, upper, levels, _ = recommend_dynamic_grid(price, recent)
    if not lower < price < upper:
        raise ValueError("價格精度不足以規劃有效區間。")

    # Fewer levels in volatile bands. Ratios are explicit research defaults,
    # not estimated optimal exposure or an authorization to buy.
    if atr_fraction >= 0.06:
        initial = 0.15
        levels = max(3, levels - 4)
    elif atr_fraction >= 0.03:
        initial = 0.25
        levels = max(3, levels - 2)
    else:
        initial = 0.40
    return SatelliteGridSuggestion(lower, upper, levels, (upper - lower) / (levels - 1),
                                   initial, atr, atr_fraction, session.date())


def evaluate_satellite_lifecycle(
    *, history, lower, as_of, fundamental_status=None, fundamental_as_of=None,
    institutional_net=None, consecutive_sell_days=3,
):
    """Evaluate invalidation before considering promotion; emit display-only alerts.

    Fundamental state is upstream verified evidence. An institutional series
    must use signed net shares for the *same* symbol and exchange sessions.
    """
    session = _day(as_of)
    if not isinstance(consecutive_sell_days, int) or isinstance(consecutive_sell_days, bool) or consecutive_sell_days < 2:
        raise ValueError("連續賣超條件至少需要兩個交易日。")
    try:
        floor = float(lower)
    except (TypeError, ValueError, OverflowError):
        floor = float("nan")
    closes = pd.Series(dtype=float)
    try:
        closes = _daily(history, session, ["Close"])["Close"]
    except ValueError:
        pass

    failed, gaps = [], []
    if closes.empty or not np.isfinite(closes.iloc[-1]) or closes.iloc[-1] <= 0:
        gaps.append("缺本次研究日有效收盤價")
    elif not np.isfinite(floor) or floor <= 0:
        gaps.append("缺有效網格下緣")
    elif closes.iloc[-1] < floor:
        failed.append(f"已核對收盤 {closes.iloc[-1]:.2f} 跌破區間下緣 {floor:.2f}")

    try:
        evidence_day = _day(fundamental_as_of) if fundamental_as_of is not None else None
    except (TypeError, ValueError, OverflowError):
        evidence_day = None
    if (fundamental_status not in ("stable", "deteriorating") or evidence_day is None
            or not 0 <= (session - evidence_day).days <= 180):
        gaps.append("缺已核對且有效的基本面狀態")
    elif fundamental_status == "deteriorating":
        failed.append(f"基本面惡化已核對（{evidence_day:%Y-%m-%d}）")

    if isinstance(institutional_net, pd.Series) and len(closes) >= consecutive_sell_days:
        try:
            net = pd.to_numeric(_dated(institutional_net, session), errors="coerce")
            aligned = net.reindex(closes.index[-consecutive_sell_days:])
        except ValueError:
            aligned = pd.Series(dtype=float)
        if len(aligned) != consecutive_sell_days or not np.isfinite(aligned).all():
            gaps.append("缺與最近價格交易日對齊的法人淨買賣超")
        elif aligned.lt(0).all():
            failed.append(f"法人連續 {consecutive_sell_days} 個交易日賣超")
    else:
        gaps.append("缺與最近價格交易日對齊的法人淨買賣超")

    if failed:
        return SatelliteLifecycle("失效", tuple(failed + gaps), session.date())
    if gaps:
        return SatelliteLifecycle("僅觀察", tuple(gaps), session.date())
    window = closes.tail(21)
    if len(window) < 21 or not np.isfinite(window).all() or window.le(0).any():
        return SatelliteLifecycle("僅觀察", ("缺完整 MA20 比對資料",), session.date())
    before = float(window.iloc[:-1].mean())
    current = float(window.iloc[1:].mean())
    if closes.iloc[-2] <= before and closes.iloc[-1] > current:
        return SatelliteLifecycle("可評估升核心", ("收盤重新站上 MA20；不自動轉為核心。",), session.date())
    return SatelliteLifecycle("衛星有效", ("未觸發本次已核對條件；不表示未來沒有風險。",), session.date())
