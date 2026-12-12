"""On-demand comparison from a plan selected in the parameter generator."""

from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from .chart_quotes import load_chart_market_quote
from .fixed_grid_study import FIXED_GRID_VERSION, maximum_decline, replay_fixed_grid
from .module_registry import FIXED_GRID_PLAN_KEY
from .quote_contract import QuoteStatus


MODE_NAMES = {1:"固定比例再平衡",2:"固定股數",3:"庫存比例"}


def render_fixed_grid(selected_stock):
    st.subheader("固定價位回測")
    plan = st.session_state.get(FIXED_GRID_PLAN_KEY)
    if plan is None or plan.symbol != selected_stock:
        st.info("請從參數生成頁送出目前標的的配置。")
        return
    st.write(f"{plan.symbol} · {MODE_NAMES[plan.mode]} · {plan.lower:,.2f} 至 {plan.upper:,.2f} · {plan.count} 格")
    st.caption(f"共同研究本金 {plan.capital:,.0f}，網格初始持股比例 {plan.stock_pct:.0f}%。")
    with st.form("workbench_fixed_grid"):
        analysis = st.radio("價位來源",("以前 60 筆日線校準","使用送出的既定價位"),horizontal=True)
        fields = st.columns(3)
        costs = tuple(field.number_input(label,0.0,5.0,None,step=0.01,format="%.4f")
                      for field,label in zip(fields,("手續費（%）","賣出稅（%）","滑價（%）"),strict=True))
        submitted = st.form_submit_button("執行固定價位比較")
    if not submitted:
        return
    if any(cost is None for cost in costs):
        st.warning("請填寫三項交易成本，可輸入零。")
        return
    frame, quote = load_chart_market_quote(plan.symbol,{"p":"1y","i":"1d","auto_adjust":True})
    if frame is None:
        st.warning("目前無法取得有效日線。")
        return
    zone = ZoneInfo("Asia/Taipei" if plan.symbol.endswith((".TW",".TWO")) else "America/New_York")
    frame = frame.loc[frame.index.date < datetime.now(zone).date()]
    try:
        result = replay_fixed_grid(frame,plan,costs,calibrate=analysis=="以前 60 筆日線校準")
    except ValueError as error:
        st.warning(str(error))
        return
    if quote.status is QuoteStatus.LAST_VALID:
        st.warning("使用最後有效的日線資料。")
    if result.calibration_through is None:
        st.caption("既定價位用於回顧該歷史期間，僅呈現該設定套用過去價格的結果。")
    else:
        st.caption(f"校準截至 {result.calibration_through:%Y-%m-%d}。")
    st.caption(f"{quote.source} · 版本 {FIXED_GRID_VERSION} · "
               f"評估 {result.evaluation_start:%Y-%m-%d} 至 {result.evaluation_end:%Y-%m-%d} · "
               f"{result.plan.lower:,.2f} 至 {result.plan.upper:,.2f} · {result.plan.count} 格")
    st.caption("用調整後日線，收盤跨格的訊號於下一收盤試算。初始交易及後續交易均以整股計算。"
               "買進持有使用同一筆本金、資料及成本。資產路徑估列賣出費用，累計成本為實際假設成交費用。")
    st.dataframe([{"策略":label,"期末資產":float(path[-1]),"最大回撤 %":float(maximum_decline(path)),
                   "成交成本":float(cost),"總報酬 %":float((path[-1]/path[0]-1)*100)}
                  for label,path,cost in (("固定價位網格",result.grid_path,result.grid_cost),
                                          ("買進持有",result.hold_path,result.hold_cost))],hide_index=True)
