"""Validate daily price coverage against a reference exchange schedule."""

import re

import pandas as pd

from .taiwan_closes import TAIWAN_TICKER


TPEX_MARKET = "TPEx"


def reference_market(ticker, is_taiwan):
    symbol = ticker.strip().upper()
    if is_taiwan:
        if symbol.endswith(".TWO") and TAIWAN_TICKER.fullmatch(symbol):
            return TPEX_MARKET, "櫃買中心"
        return ("XTAI", "臺灣證券交易所") if symbol.endswith(".TW") else None
    if re.fullmatch(r"[A-Z]{1,6}(?:-[A-Z])?", symbol):
        return "XNYS", "紐約證交所（美股共同交易日參照）"
    return None


def completed_session_dates(start, end, exchange, *, observed_at=None, closed_dates=()):
    import exchange_calendars as calendars

    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    padding = pd.Timedelta(days=10)
    calendar = calendars.get_calendar(exchange, start=start-padding, end=end+padding)
    schedule = calendar.schedule.loc[start:end]
    if closed_dates:
        schedule = schedule.drop(pd.DatetimeIndex(closed_dates), errors="ignore")
    observed = pd.Timestamp.now(tz="UTC") if observed_at is None else pd.Timestamp(observed_at)
    if observed.tzinfo is None:
        raise ValueError("行情核對時間缺少時區。")

    if schedule.empty:
        raise ValueError("指定期間沒有可核對的參照交易日。")
    pending = schedule.index[schedule["close"] > observed]
    if len(pending):
        raise ValueError(f"指定區間含尚未正式收盤的交易日（{pending[0].date()}）。")
    return schedule.index


def check_daily_sessions(index, start, end, exchange, *, observed_at=None, closed_dates=()):
    sessions = completed_session_dates(start, end, exchange, observed_at=observed_at, closed_dates=closed_dates)
    return match_session_dates(index, sessions)


def match_session_dates(index, sessions):
    dates = pd.DatetimeIndex(index).tz_localize(None).normalize()
    if dates.hasnans or dates.has_duplicates or not dates.is_monotonic_increasing:
        raise ValueError("日線日期無法辨識、有重複或未依日期排序。")
    missing = sessions.difference(dates)
    extra = dates.difference(sessions)
    if len(missing) or len(extra):
        issues = []
        for label, values in (("缺少參照交易日", missing), ("參照日曆未列的日線", extra)):
            if len(values):
                examples = "、".join(values[:5].strftime("%Y-%m-%d"))
                issues.append(f"{label} {len(values)} 筆（{examples}）")
        raise ValueError("；".join(issues) + "。請先核對休市、停牌及行情來源。")
    return len(sessions)
