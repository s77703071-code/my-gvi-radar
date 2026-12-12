"""Classify holdout dates using only the preceding broad market closes."""

import numpy as np
import pandas as pd
import yfinance as yf


REFERENCE_INDEX = {"XTAI": "^TWII", "XNYS": "^GSPC"}
LOOKBACK = 60
BOUNDARY = 0.05
REGIMES = ("上行", "盤整", "下行")
MIN_SAMPLE = 5


def read_market_index(symbol, sessions, currency):
    instrument = yf.Ticker(symbol)
    frame = instrument.history(start=sessions[0].date().isoformat(),
                               end=(sessions[-1] + pd.Timedelta(days=1)).date().isoformat(),
                               interval="1d", auto_adjust=False, actions=False, keepna=True, timeout=8)
    metadata = instrument.history_metadata
    if metadata.get("instrumentType") != "INDEX" or metadata.get("currency") != currency:
        raise ValueError("行情未驗證為同幣別的市場指數。")
    return frame["Close"]


def classify_market(close, sessions):
    if not isinstance(close, pd.Series) or not isinstance(close.index, pd.DatetimeIndex):
        raise ValueError("市場指數缺少可核對的收盤日期。")
    prices = pd.to_numeric(close, errors="coerce").copy()
    prices.index = prices.index.tz_localize(None).normalize()
    if not prices.index.equals(sessions) or not np.isfinite(prices).all() or prices.le(0).any():
        raise ValueError("市場指數缺少已核對的共同交易日或有效收盤價。")
    known_change = prices.pct_change(LOOKBACK, fill_method=None).shift(1)
    direction = pd.Series(pd.NA, index=sessions, dtype="string")
    direction.loc[known_change.notna()] = "盤整"
    direction.loc[known_change.ge(BOUNDARY)] = "上行"
    direction.loc[known_change.le(-BOUNDARY)] = "下行"
    return prices, direction


def summarize_regimes(regimes, strategy_returns, benchmark_returns):
    if not regimes.index.equals(strategy_returns.index) or not regimes.index.equals(benchmark_returns.index):
        raise ValueError("策略與市場走勢的日期不一致。")
    rows = []
    for label in REGIMES:
        mask = regimes.eq(label).fillna(False)
        days = int(mask.sum())
        values = {"strategy_mean": None, "benchmark_mean": None, "excess_mean": None}
        if days >= MIN_SAMPLE:
            strategy = float(strategy_returns[mask].mean())
            benchmark = float(benchmark_returns[mask].mean())
            values = {"strategy_mean": strategy, "benchmark_mean": benchmark, "excess_mean": strategy - benchmark}
        rows.append({"regime": label, "sessions": days, **values})
    return rows
