"""Calculate historical price risk only when the member requests it."""

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import streamlit as st

from .chart_quotes import load_chart_market_quote
from .historical_risk import MINIMUM_INTERVALS, measure_price_risk, price_intervals
from .quote_contract import QuoteStatus


PERIODS = {"三個月":"3mo","六個月":"6mo","一年":"1y"}


def _percent(value):
    return f"{value:.2f}%" if value is not None else "資料不足"


def _valuation_weights(rows, values, chart_symbol, selected):
    totals = dict.fromkeys(selected,Decimal(0))
    for row, value in zip(rows,values,strict=True):
        symbol = chart_symbol(row)
        if symbol in totals:
            if value is None:
                return None
            totals[symbol] += value
    total = sum(totals.values())
    return {symbol:float(value/total) for symbol,value in totals.items()} if total else None


def render_historical_risk(rows, assets, chart_symbol, *, key, demo):
    st.caption("依來源調整後日線計算原幣價格變動。配對須有相同起訖日，每項至少使用 "
               f"{MINIMUM_INTERVALS} 個區間。未納入匯率、交易及入出金，年化採 252 日比例。")
    if demo:
        st.info("示範模式使用固定帳本，請切回實際持倉查詢歷史價格。")
        return
    available = tuple(sorted({symbol for row in rows if (symbol := chart_symbol(row))}))
    if not available:
        st.info("目前沒有可核對日線代碼的持倉。")
        return
    with st.form(f"{key}_price_risk"):
        first, second = st.columns((2,1))
        selected = first.multiselect("研究持倉",available,default=available[:3],max_selections=6)
        period = second.selectbox("歷史期間",tuple(PERIODS))
        submitted = st.form_submit_button("計算歷史價格風險")
    if not submitted:
        return
    if not selected:
        st.info("請選擇至少一個研究持倉。")
        return
    returns = {}
    provenance = {}
    for symbol in selected:
        frame, quote = load_chart_market_quote(symbol,{"p":PERIODS[period],"i":"1d","auto_adjust":True})
        zone = ZoneInfo("Asia/Taipei" if symbol.endswith((".TW",".TWO")) else "America/New_York")
        returns[symbol] = price_intervals(frame,datetime.now(zone).date())
        provenance[symbol] = quote
    weights = _valuation_weights(rows,assets.positions,chart_symbol,selected)
    result = measure_price_risk(returns,weights)
    st.dataframe([{"標的":symbol,"年化價格波動率":_percent(volatility),"樣本區間":count,
        "來源":provenance[symbol].source,"資料狀態":{
            QuoteStatus.AVAILABLE:"可用",QuoteStatus.LAST_VALID:"沿用最後有效",QuoteStatus.UNAVAILABLE:"缺資料",
        }.get(provenance[symbol].status,"待查"),
        "使用起日":returns[symbol].index[0][0] if count else None,
        "使用迄日":returns[symbol].index[-1][1] if count else None}
        for symbol,count,volatility in result.metrics],hide_index=True)
    if result.pairs:
        st.dataframe([{"第一標的":first,"第二標的":second,"共同區間":count,
            "價格變動相關係數":f"{correlation:.4f}" if correlation is not None else "資料不足或價格無變動"}
            for first,second,count,correlation in result.pairs],hide_index=True)
    st.metric("所選子組合年化價格波動率",_percent(result.weighted_volatility))
    st.caption(f"使用 {result.weighted_intervals} 個共同區間，依目前帳本市值加權。每一市場均排除當地當日資料。")
