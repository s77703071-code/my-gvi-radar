"""Validate chart quotes and preserve the last usable response per view."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf

from .quote_contract import MarketQuote, QuoteKind, QuoteStatus


CHART_QUOTE_SOURCE = "Yahoo Finance"


CALENDAR_PERIODS = {"1季": 3, "半年": 6, "1年": 12}


def calendar_period_start(date, months):
    date = pd.Timestamp(date)
    first_month = (date.month - 1) // months * months + 1
    return date.replace(month=first_month, day=1)


def _aggregate_monthly_bars(frame, months, first_day, last_day):
    month_index = frame.index.tz_localize(None).to_period("M")
    # One valid source bar is required for every month in the calendar period.
    usable = ~month_index.duplicated(keep=False)
    usable &= np.isfinite(frame["Volume"]) & frame["Volume"].ge(0)
    frame = frame.loc[usable]
    month_index = month_index[usable]
    bucket_ends = pd.DatetimeIndex([
        calendar_period_start(date, months) + pd.offsets.MonthEnd(months)
        for date in month_index.to_timestamp()
    ])
    grouped = frame.groupby(bucket_ends)
    rules = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    if "Adj Close" in frame.columns:
        rules["Adj Close"] = "last"
    result = grouped.agg(rules).loc[grouped.size().eq(months)]
    result.index.name = frame.index.name
    result = result.loc[result.index <= last_day]
    if first_day is not None:
        result = result.loc[result.index.map(lambda date: calendar_period_start(date, months)) >= first_day]
    return result


def download_chart_history(ticker, config, *, start=None, end=None, timeout=None):
    """Download one price history. The optional end date is inclusive."""
    months = config.get("calendar_months")
    options = {name: config[name] for name in ("auto_adjust",) if name in config}
    if start is None:
        options["period"] = config["p"]
    else:
        options["start"] = f"{pd.Timestamp(start):%Y-%m-%d}"
        options["end"] = f"{pd.Timestamp(end) + pd.Timedelta(days=1):%Y-%m-%d}"
    if timeout is not None:
        options["timeout"] = timeout
    frame = yf.download(ticker, interval=config["i"], progress=False, **options)
    if not isinstance(frame, pd.DataFrame) or not isinstance(frame.index, pd.DatetimeIndex):
        return None
    if isinstance(frame.columns, pd.MultiIndex):
        frame = frame.droplevel(list(range(1, frame.columns.nlevels)), axis="columns")
    prices = ["Open", "High", "Low", "Close"]
    if not frame.columns.is_unique or not set(prices + ["Volume"]).issubset(frame.columns):
        return None
    frame = frame.copy()
    for name in prices + ["Volume"]:
        frame[name] = pd.to_numeric(frame[name], errors="coerce")
    quote = frame[prices]
    valid = frame.index.notna() & np.isfinite(quote).all(axis=1) & (quote > 0).all(axis=1)
    valid &= frame["High"].ge(quote.max(axis=1)) & frame["Low"].le(quote.min(axis=1))
    frame = frame.loc[valid].sort_index(kind="stable")
    if months and not frame.empty:
        timezone = "Asia/Taipei" if ticker.endswith((".TW", ".TWO")) else "America/New_York"
        last_day = pd.Timestamp(datetime.now(ZoneInfo(timezone)).date()) - pd.Timedelta(days=1)
        if end is not None:
            last_day = min(last_day, pd.Timestamp(end))
        frame = _aggregate_monthly_bars(frame, months, pd.Timestamp(start) if start is not None else None, last_day)
    frame = frame.loc[~frame.index.duplicated(keep="last")]
    return frame if not frame.empty else None


def _current_chart_frame(ticker, config):
    return download_chart_history(ticker, config)


def load_chart_quote(ticker, config):
    key = (ticker, config["p"], config["i"], config.get("auto_adjust"), config.get("calendar_months"))
    cache = st.session_state.setdefault("public_chart_quote_cache", {})
    previous = cache.get(key)
    try:
        frame = _current_chart_frame(ticker, config)
    except Exception:
        frame = None
    if frame is None or (previous is not None and frame.index[-1].value < previous.index[-1].value):
        return previous.copy() if previous is not None else None, True
    cache.pop(key, None)
    cache[key] = frame
    if len(cache) > 12:
        cache.pop(next(iter(cache)))
    return frame.copy(), False


def load_chart_market_quote(ticker, config):
    frame, failed = load_chart_quote(ticker, config)
    currency = "TWD" if ticker.endswith((".TW", ".TWO")) else None
    if frame is None:
        quote = MarketQuote(ticker, CHART_QUOTE_SOURCE, QuoteKind.CHART_BAR,
                            QuoteStatus.UNAVAILABLE, currency=currency)
    else:
        stamp = frame.index[-1]
        as_of = stamp if config["i"].endswith("m") else stamp.date()
        status = QuoteStatus.LAST_VALID if failed else QuoteStatus.AVAILABLE
        quote = MarketQuote(ticker, CHART_QUOTE_SOURCE, QuoteKind.CHART_BAR, status,
                            Decimal(str(frame["Close"].iloc[-1])), as_of, currency)
    return frame, quote


def displayed_chart_quote(quote, frame, interval):
    """Bind captions and research values to the last bar actually displayed."""
    stamp = frame.index[-1]
    return replace(quote, price=Decimal(str(frame["Close"].iloc[-1])),
                   as_of=stamp if interval.endswith("m") else stamp.date())


def official_daily_chart_gap(official, chart, interval):
    if (interval != "1d" or official is None or official.symbol != chart.symbol
            or official.kind is not QuoteKind.OFFICIAL_CLOSE or chart.kind is not QuoteKind.CHART_BAR
            or official.as_of is None or chart.as_of is None):
        return None
    if chart.as_of < official.as_of:
        return (f"{chart.source} 日 K 截至 {chart.as_of:%Y-%m-%d}；"
                f"{official.source} 已取得 {official.as_of:%Y-%m-%d} 的正式收盤價。"
                "圖表沒有該日 K 棒，未以單一收盤價補造。")
    return None


def chart_time_label(timestamp, interval, ticker):
    if not interval.endswith("m"):
        return f"K 棒日期 {timestamp:%Y-%m-%d}"
    if timestamp.tzinfo is not None and ticker.endswith((".TW", ".TWO")):
        timestamp = timestamp.tz_convert(ZoneInfo("Asia/Taipei"))
    clock = f" {timestamp:%Z}" if timestamp.tzinfo is not None else ""
    return f"K 棒時間 {timestamp:%Y-%m-%d %H:%M}{clock}"
