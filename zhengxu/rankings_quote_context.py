"""Read-only same-session quote context for the institutional ranking."""

from datetime import date, timedelta
from math import isfinite
import re

import pandas as pd
import streamlit as st
import yfinance as yf

LARGE_DAILY_TURNOVER_PERCENT = 1.0  # display threshold, not a fraud or market signal


def ranking_session_date(raw):
    value = str(raw).strip()
    if re.fullmatch(r"\d{8}", value):
        value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
    elif re.fullmatch(r"\d{7}", value):
        value = f"{1911 + int(value[:3])}-{value[3:5]}-{value[5:]}"
    elif match := re.fullmatch(r"(\d{3})[/-](\d{1,2})[/-](\d{1,2})", value):
        year, month, day = map(int, match.groups())
        return date(1911 + year, month, day)
    return date.fromisoformat(value)


def _same_session_quote(frame, day):
    if not isinstance(frame, pd.DataFrame) or not isinstance(frame.index, pd.DatetimeIndex):
        return None
    cols = {"Close", "Volume"}
    if not cols.issubset(frame.columns):
        return None
    index = frame.index if frame.index.tz is None else frame.index.tz_convert("Asia/Taipei")
    match = frame.loc[index.date == day]
    if len(match) != 1:
        return None
    try:
        close, volume = (float(match.iloc[0][key]) for key in ("Close", "Volume"))
    except (ValueError, OverflowError, TypeError):
        return None
    if not isfinite(close) or not isfinite(volume) or close <= 0 or volume < 0:
        return None
    return close, volume


@st.cache_data(ttl=3600, show_spinner=False)
def _public_quote(ticker, day):
    try:
        frame = yf.Ticker(ticker).history(
            start=day.isoformat(), end=(day + timedelta(days=1)).isoformat(),
            interval="1d", auto_adjust=False, actions=False, timeout=7,
        )
        return _same_session_quote(frame, day)
    except Exception:
        return None


def render_ranking_quote_context(ticker, row, pct=None):
    if pct is None:
        pct = row.get("佔股本比(%)")
    try:
        magnitude = abs(float(pct))
    except (ValueError, TypeError, OverflowError):
        magnitude = None
    if magnitude is not None and isfinite(magnitude) and magnitude >= LARGE_DAILY_TURNOVER_PERCENT:
        st.warning(
            f"當日法人流量佔股本幅度 ≥ {LARGE_DAILY_TURNOVER_PERCENT:g}%。"
            "可能受單日大額交易或股本較小影響，請查證，不代表實際持股變化。"
        )
    try:
        day = ranking_session_date(row.get("資料日期"))
    except (ValueError, TypeError):
        st.caption("榜單資料日無法核對，未以其他交易日的價格代替。")
        return
    quote = _public_quote(ticker, day)
    if quote is None:
        st.caption(f"{day:%Y-%m-%d} 同日價格或成交量暫缺；不以其他日期替代。來源：Yahoo Finance（非官方）。")
        return
    close, volume = quote
    st.caption(
        f"{day:%Y-%m-%d} 收盤 {close:,.2f} 元，成交量 {volume:,.0f} 股。"
        "來源：Yahoo Finance（非官方），可能延遲或受查詢限制。"
    )
