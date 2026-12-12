"""Read-only portfolio performance scoped to a user-selected observation window."""

from datetime import datetime
from decimal import Decimal

import streamlit as st

from .portfolio_performance import (
    FLOW_COLUMNS, METHOD_VERSION, ExternalFlow, adjusted_performance, read_external_flows,
)
from .portfolio_risk import TAIPEI, drawdown_status, observed_snapshot_values
from .portfolio_performance_evidence import capture_adjusted_performance, verify_adjusted_performance


NO_FLOWS = "我已查核期間無外部入出金"
WITH_FLOWS = "匯入完整的外部入出金明細"
DEMO_FLOW = ExternalFlow("示範入金",datetime(2026,1,3,15,tzinfo=TAIPEI),Decimal("1000"),
                         Decimal("12000"),Decimal("13000"))


def _render_result(result, settings, count, flows):
    first, latest, deepest = st.columns(3)
    first.metric("期間時間加權報酬", f"{result.total_return_pct:+,.2f}%")
    latest.metric("最近調整後回撤", f"{result.points[-1].drawdown_pct:,.2f}%")
    deepest.metric("觀察到的最大調整後回撤", f"{result.deepest_drawdown_pct:,.2f}%")
    st.caption(f"規則 {METHOD_VERSION} · {count} 筆帳本快照 · {flows} 筆外部資金紀錄 · "
               f"入金 NT$ {result.deposits_twd:,.2f} · 出金 NT$ {result.withdrawals_twd:,.2f}")
    status = drawdown_status(result.points[-1].drawdown_pct, settings)
    if status:
        st.write(status)
    if all(abs(point.normalized_value)<Decimal("1e12") for point in result.points):
        st.line_chart([{"觀察時間": point.observed_at, "調整後淨值（期初 100）": float(point.normalized_value)}
                       for point in result.points], x="觀察時間", y="調整後淨值（期初 100）")
    st.caption("回撤採快照與入出金前的已知估值。兩個觀察點之間的高低點仍未知。")


def render_adjusted_performance(snapshots, settings, *, key, demo):
    series = observed_snapshot_values(snapshots)
    with st.expander("入出金調整後績效"):
        if demo:
            result = adjusted_performance(series,(DEMO_FLOW,))
            st.caption("固定示範使用一筆外部入金。")
            _render_result(result, settings, len(series), 1)
            return
        st.caption("選擇同一本投資組合的起訖快照。請以新臺幣填入每筆外部轉帳及轉帳當下的前後估值。"
                   "留在組合內的股息、利息、買賣和帳戶間移轉由組合估值反映。")
        if st.toggle("重跑已下載的績效證據", key=f"{key}_performance_replay"):
            archive = st.file_uploader("績效證據 JSON",type=["json"],key=f"{key}_performance_archive")
            if archive is not None:
                try:
                    verified = verify_adjusted_performance(archive.getvalue(),key,series)
                except ValueError as error:
                    st.warning(str(error))
                else:
                    st.success("快照、外部資金與調整後績效核對一致。")
                    _render_result(verified.result,verified.thresholds,verified.snapshots,verified.flows)
                    st.caption(f"重跑沿用原績效檔內的已存門檻。來源指紋 {verified.digest}")
            return
        st.download_button("下載入出金 CSV 範本", ",".join(FLOW_COLUMNS)+"\n", file_name="portfolio-cash-flows.csv",
                           mime="text/csv", key=f"{key}_performance_template")
        mode = st.radio("外部資金紀錄", (WITH_FLOWS,NO_FLOWS), index=None, key=f"{key}_performance_mode")
        if mode is None:
            return
        with st.form(f"{key}_performance"):
            stamp_label = lambda stamp: stamp.strftime("%Y-%m-%d %H:%M:%S %Z")
            times = [stamp for stamp,_ in series]
            cols = st.columns(2)
            start = cols[0].selectbox("起始快照", times, format_func=stamp_label)
            end = cols[1].selectbox("結束快照", times, index=len(times)-1, format_func=stamp_label)
            upload = st.file_uploader("入出金 CSV", type=["csv"],
                help="時間需含時區，例如 2026-03-02T14:30:00+08:00。入金用正數，出金用負數。"
            ) if mode == WITH_FLOWS else None
            agreed = st.checkbox("我已核對本期間所有外部入出金和轉帳前後估值")
            submit = st.form_submit_button("計算調整後績效")
        if not submit:
            return
        if not agreed:
            st.warning("請先確認所選期間的外部資金資料完整。")
            return
        try:
            if mode == WITH_FLOWS and upload is None:
                raise ValueError("請提供本期間完整的入出金 CSV。")
            flows = read_external_flows(upload.getvalue()) if upload is not None else ()
            selected = tuple(entry for entry in series if start<=entry[0]<=end)
            result = adjusted_performance(selected,flows)
        except ValueError as error:
            st.warning(str(error))
            return
        _render_result(result, settings, len(selected), len(flows))
        try:
            record, fingerprint = capture_adjusted_performance(key,selected,flows,result,settings)
        except ValueError as error:
            st.warning(str(error))
        else:
            st.download_button("下載本次績效證據 JSON", record,
                               file_name=f"zhengxu-adjusted-performance-{fingerprint[:12]}.json",
                               mime="application/json", key=f"{key}_performance_export")
            st.caption("檔案含所選快照與入出金明細，供本人保管及用同一帳本重跑。")
