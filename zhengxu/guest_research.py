"""Read-only visitor workbench: public price bars and bounded calculations, no account APIs."""
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

from .backtest import analyze_indicator_backtest, compute_backtest_indicators, run_strategy_backtest
from .chart_view import daily_candlestick
from .guest_access import GUEST_MODULES

POOL = {"2330.TW": "台積電", "2603.TW": "長榮", "2207.TW": "和泰車", "3293.TWO": "鈊象"}
COLUMNS = ["Open", "High", "Low", "Close", "Volume"]
SOURCE = "Yahoo Finance 歷史調整日線（非官方即時價、非未調整收盤）"
ACTIONS = tuple(GUEST_MODULES.values())
CAPITAL = 100_000.0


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


@st.cache_data(ttl=900, max_entries=8, show_spinner=False)
def _load_price_window(symbol, taipei_day):
    # Only called with an allowlisted name and the server's own date, never user-supplied vendor parameters.
    try:
        raw=yf.download(symbol,period="1y",interval="1d",auto_adjust=True,progress=False,threads=False,timeout=6)
    except Exception:
        return pd.DataFrame(columns=COLUMNS)
    return _verified_bars(raw, pd.Timestamp(taipei_day))


def read_prices(symbol):
    if symbol not in POOL:
        raise ValueError("標的不在公開試用名單。")
    return _load_price_window(symbol, datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat())


def _market_view(symbol, prices):
    if prices.empty:
        st.info("目前沒有可用日線；不顯示範例行情替代真實資料。")
        return
    st.metric("最近可用調整收盤（新台幣）", f"{prices['Close'].iloc[-1]:,.2f}")
    st.caption(f"資料源：{SOURCE}｜資料日：{prices.index[-1]:%Y-%m-%d}｜不含當日未完成行情。")
    plot=go.Figure(daily_candlestick(prices.tail(90), symbol))
    plot.update_layout(xaxis_rangeslider_visible=False, margin=dict(l=12,r=12,t=8,b=22), height=380)
    plot.update_xaxes(tickformat="%Y-%m-%d", hoverformat="%Y-%m-%d")
    st.plotly_chart(plot, width="stretch")


def _screen_view(window, data):
    passed, failed, missing = [],0,[]
    for symbol,name in POOL.items():
        prices=data[symbol]
        if len(prices) < window:
            missing.append(symbol)
            continue
        current=float(prices["Close"].iloc[-1])
        ma=float(prices["Close"].tail(window).mean())
        if current > ma:
            passed.append({"代碼":symbol,"名稱":name,"調整收盤":current,
                           "均價":round(ma,2),"資料日":prices.index[-1].date().isoformat()})
        else:
            failed+=1
    st.caption(f"母體 {len(POOL)} 檔｜符合 {len(passed)}｜未達條件 {failed}｜資料不足 {len(missing)}。來源：{SOURCE}。")
    if missing:
        st.warning("日線不足，未參加篩選：" + "、".join(missing))
    if passed:
        st.dataframe(passed,hide_index=True,width="stretch")
    else:
        st.info("這次沒有符合條件的標的；資料不足不等於未達標。")


def _backtest_view(symbol,window,prices):
    if len(prices) < max(60,window+2):
        st.info("可用日線不足，沒有執行回測。")
        return
    calc=compute_backtest_indicators(prices,ma_entry_p=window,ma_exit_p=window)
    quiet={k:"停用" for k in ("kd_mode","macd_mode","vol_mode","rsi_mode","bb_mode")}
    entry={**quiet,"ma_mode":"突破均線","ma_p":window,"match_mode":"ALL"}
    exit_rules={**quiet,"ma_mode":"跌破均線","ma_p":window,"stop_loss_pct":0.0,"trailing_stop_pct":0.0}
    dates=prices.index.strftime("%Y-%m-%d").tolist()
    trades=run_strategy_backtest(calc,entry,exit_rules,dates,next_open=True)
    result=analyze_indicator_backtest(calc,trades,CAPITAL,.1425,.3,.05,"1日",True)
    if not result:
        st.info("資料不足以計算報酬。")
        return
    st.caption(f"資料源：{SOURCE}｜期間：{dates[0]} 至 {dates[-1]}｜{len(dates)} 根日 K。")
    st.caption(f"規則：收盤穿越 MA{window}，下一根開盤模擬成交；示例本金 NT$100,000，手續費 0.1425%、賣出稅 0.3%、滑價 0.05%。這是歷史研究，非委託模擬或收益保證。")
    row=result["strategy_metrics"]
    baseline=result["benchmark_metrics"]
    table=[{"策略":"均線進出","總報酬":f"{row['cumulative_return']:+.2%}",
            "最大回撤":f"{row['mdd']:.2%}","已平倉筆數":str(row["trade_count"])},
           {"策略":"買進持有","總報酬":f"{baseline['cumulative_return']:+.2%}",
            "最大回撤":f"{baseline['mdd']:.2%}","已平倉筆數":"不適用"}]
    st.dataframe(table,hide_index=True,width="stretch")


def render_guest_research(allowed):
    available = tuple(label for code,label in GUEST_MODULES.items() if code in allowed)
    if not available:
        st.info("訪客工具目前未開放。")
        return
    st.subheader("公開研究工具 · 免登入")
    st.caption("使用歷史市場資料與實際計算；首批限定 4 檔台股。只保留本次操作，不建立帳號、不儲存個人資料，也不呼叫 AI。")
    action=st.radio("公開工具",available,key="guest_research_action",horizontal=True)
    if action not in available:
        st.info("此工具目前需要登入。")
        return
    symbol=next(iter(POOL))
    if action != ACTIONS[1]:
        symbol=st.selectbox("股票",tuple(POOL),format_func=lambda s:f"{POOL[s]}（{s}）",key="guest_research_symbol")
    window=20
    if action != ACTIONS[0]:
        window=st.selectbox("均線天數",(20,60),key="guest_research_window")
    selection=(action,symbol,window)
    if st.button("執行公開工具",key="guest_research_run",type="primary"):
        universe = tuple(POOL) if action == ACTIONS[1] else (symbol,)
        with st.spinner("讀取公開歷史日線…"):
            data = {item:read_prices(item) for item in universe}
        st.session_state["guest_research_ran"] = (selection,data)
    recent = st.session_state.get("guest_research_ran")
    if recent is None or recent[0] != selection:
        st.info("選好條件後按執行，不會自動向資料源發送查詢。")
        return
    data = recent[1]
    # Only these three public handlers can run. Do not route through account analysis/tool hubs.
    if action == ACTIONS[0]:
        _market_view(symbol,data[symbol])
    elif action == ACTIONS[1]:
        _screen_view(window,data)
    elif action == ACTIONS[2]:
        _backtest_view(symbol,window,data[symbol])
