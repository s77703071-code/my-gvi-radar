"""Resolve completed daily research bars for the scheduled three-radar scan."""

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
import re

import numpy as np
import pandas as pd

from .radar_scan import RadarScan, scan_radar_symbol


MINIMUM_BARS = 50
# Keep the preceding session so both current and prior momentum can use 252 bars.
MAXIMUM_BARS = 253
TAIWAN_SYMBOL = re.compile(r"[0-9][0-9A-Z]{3,7}\.(?:TW|TWO)")
US_SYMBOL = re.compile(r"[A-Z]{1,6}(?:-[A-Z])?")


@dataclass(frozen=True)
class CompletedDailyBars:
    symbol: str
    trading_day: date
    exchange_reference: str
    closed_at: pd.Timestamp
    observed_at: pd.Timestamp
    history: pd.DataFrame


@dataclass(frozen=True)
class CompletedRadarScan(CompletedDailyBars):
    result: RadarScan


def radar_reference(symbol):
    name = symbol.strip().upper()
    if TAIWAN_SYMBOL.fullmatch(name):
        return name, "XTAI", "Asia/Taipei"
    if US_SYMBOL.fullmatch(name):
        return name, "XNYS", "America/New_York"
    raise ValueError("無法核對三雷達標的的參照交易日。")


@lru_cache(maxsize=8)
def _calendar(exchange, year):
    import exchange_calendars

    return exchange_calendars.get_calendar(exchange, start=f"{year-2}-12-01", end=f"{year+1}-01-31")


def completed_daily_bars(history, exchange, zone, observed_at):
    timestamp = pd.Timestamp(observed_at)
    if timestamp.tzinfo is None:
        raise ValueError("行情核對需要有時區的時間。")
    current_day = timestamp.tz_convert(zone).date()
    schedule = _calendar(exchange,current_day.year).schedule.loc[:str(current_day)]
    complete = schedule.loc[schedule["close"]<=timestamp].tail(MAXIMUM_BARS)
    if complete.empty:
        raise ValueError("無法核對已完成的參照交易日。")

    if (not isinstance(history.index, pd.DatetimeIndex) or not history.columns.is_unique
            or not {"Close","Volume"} <= set(history.columns)):
        raise ValueError("行情缺可核對日期、收盤或成交量。")
    index = history.index
    if index.tz is not None:
        index = index.tz_convert(zone).tz_localize(None)
    index = index.normalize()
    if index.hasnans or index.has_duplicates or not index.is_monotonic_increasing:
        raise ValueError("行情日期無法辨識、有重複或未依序排列。")
    if (index>pd.Timestamp(current_day)).any():
        raise ValueError("行情含晚於本次查核時間的日期。")
    last_day = complete.index[-1]
    closed = history.copy(deep=False)
    closed.index = index
    closed = closed.loc[complete.index[0]:last_day].copy()
    if len(closed)<MINIMUM_BARS or closed.index[-1]!=last_day:
        raise ValueError("最新已完成的行情未到齊，或可用日線少於 50 根。")
    expected = complete.loc[closed.index[0]:last_day].index
    values = closed[["Close","Volume"]].apply(pd.to_numeric,errors="coerce")
    if (not expected.equals(closed.index) or not np.isfinite(values.to_numpy()).all()
            or (values["Close"]<=0).any() or (values["Volume"]<0).any()):
        raise ValueError("行情缺交易日或有無效價格與成交量。")
    closed[["Close","Volume"]] = values
    return closed,last_day.date(),complete.iloc[-1]["close"]


def read_completed_daily_bars(symbol, observed_at, company):
    name, exchange, zone = radar_reference(symbol)
    seen_at = pd.Timestamp(observed_at)
    history = company.history(period="2y", interval="1d", auto_adjust=True, timeout=12)
    bars, trade_day, closed_at = completed_daily_bars(history,exchange,zone,seen_at)
    return CompletedDailyBars(name,trade_day,exchange,closed_at,seen_at,bars)


def scan_completed_radar(symbol, observed_at, company, chosen):
    bars = read_completed_daily_bars(symbol,observed_at,company)
    result = scan_radar_symbol(bars.symbol,"1日",bars.history,company,chosen)
    return CompletedRadarScan(bars.symbol,bars.trading_day,bars.exchange_reference,
                              bars.closed_at,bars.observed_at,bars.history,result)
