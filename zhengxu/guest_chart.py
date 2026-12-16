"""Read-only daily TWSE candlesticks. No account APIs or strategies."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .chart_view import daily_candlestick
from .guest_prices import DATASET, LICENSE, read_twse_public

POOL = {"2330.TW": "台積電", "2603.TW": "長榮", "2207.TW": "和泰車", "2395.TW": "研華"}
COLUMNS = ["Open", "High", "Low", "Close", "Volume"]
SOURCE = "證期局／臺灣證券交易所盤後個股日成交（開放資料集 11549，未還原日線）"


def _verified_bars(raw, today):
    if not isinstance(raw, pd.DataFrame) or not isinstance(raw.index, pd.DatetimeIndex):
        return pd.DataFrame(columns=COLUMNS)
    frame = raw.copy()
    if isinstance(frame.columns, pd.MultiIndex):
        frame.columns = frame.columns.get_level_values(0)
    if frame.columns.has_duplicates or not set(COLUMNS).issubset(frame.columns):
        return pd.DataFrame(columns=COLUMNS)
    frame = frame[COLUMNS].apply(pd.to_numeric, errors="coerce").replace([np.inf,-np.inf],np.nan).dropna()
    # Preserve the exchange's calendar label. Never show an in-progress today's bar.
    frame.index = frame.index.tz_localize(None).normalize()
    frame = frame.loc[(frame.index < today) & (frame.index >= today - pd.Timedelta(days=370))]
    valid = ((frame[["Open","High","Low","Close"]] > 0).all(axis=1)
             & (frame["Volume"] >= 0)
             & (frame["High"] >= frame[["Close","Open","Low"]].max(axis=1))
             & (frame["Low"] <= frame[["Close","Open"]].min(axis=1)))
    frame = frame.loc[valid & ~frame.index.duplicated(keep=False)].sort_index()
    return frame.tail(260)


def read_prices(symbol):
    if symbol not in POOL:
        raise ValueError("標的不在公開試用名單。")
    clock=datetime.now(ZoneInfo("Asia/Taipei"))
    today=clock.date()
    last=today if clock.time()>=time(13,40) else today-timedelta(days=1)
    reports=read_twse_public(tuple(code[:-3] for code in POOL),last.isoformat())
    return _verified_bars(reports[symbol],pd.Timestamp(last)+pd.Timedelta(days=1))


def _market_view(symbol, prices):
    if prices.empty:
        st.info("目前沒有可用日線；不顯示範例行情替代真實資料。")
        return
    st.metric("最近可用盤後收盤（新台幣）", f"{prices['Close'].iloc[-1]:,.2f}")
    st.caption(f"資料源：{SOURCE}｜資料日：{prices.index[-1]:%Y-%m-%d}｜可用日線 {len(prices)} 根｜不是即時價。")
    if len(prices) == 1:
        st.info("目前只有一根核對過的日線，尚不能觀察歷史走勢。")
    plot=go.Figure(daily_candlestick(prices.tail(90), symbol))
    plot.update_layout(xaxis_rangeslider_visible=False, margin=dict(l=12,r=12,t=8,b=22), height=380)
    plot.update_xaxes(tickformat="%Y-%m-%d", hoverformat="%Y-%m-%d")
    st.plotly_chart(plot, width="stretch")


def render_guest_chart():
    st.subheader("公開 K 線 · 免登入")
    st.caption(f"首批 4 檔上市股｜[個股日成交資訊]({DATASET})｜[政府資料開放授權條款第 1 版]({LICENSE})")
    st.caption("唯讀盤後日線；歷史不足時不會用範例行情或第三方資料補造。")
    symbol = st.selectbox("股票", tuple(POOL), format_func=lambda s: f"{POOL[s]}（{s}）", key="guest_chart_symbol")
    if st.button("查詢 K 線", type="primary", key="guest_chart_run"):
        with st.spinner("讀取公開日線…"):
            st.session_state["guest_chart_result"] = (symbol, read_prices(symbol))
    recent = st.session_state.get("guest_chart_result")
    if recent and recent[0] == symbol:
        _market_view(symbol, recent[1])
    else:
        st.info("選好股票後按查詢。")
