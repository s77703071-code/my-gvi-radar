"""Show and control an account's archived backtest job."""

from uuid import UUID

import streamlit as st

from .foundation import ServiceReadError, failure_message, feature_enabled
from .simulation_api import request_simulation_rpc


STATES = {
    "queued": "等候執行",
    "running": "正在執行",
    "completed": "已完成",
    "failed": "執行失敗",
    "cancelled": "已取消",
}
OUTCOMES = {
    "matched": "重跑結果與保存時一致。",
    "different": "重跑結果與原存檔有差異，請查看保存的證據及版本。",
    "invalid_evidence": "保存資料或策略版本無法執行，仍可下載原始證據。",
    "worker_error": "背景程式執行失敗。",
    "timeout": "背景回測逾時。",
}


def render_backtest_job(account, run_id):
    if not feature_enabled("GVI_BACKTEST_JOBS"):
        return
    st.markdown("**背景重跑**")
    try:
        run_id = str(UUID(run_id))
        job = request_simulation_rpc(account, "gvi_read_backtest_job", {"p_run": run_id})
        if job is not None:
            status = job["status"]
            st.text(STATES[status])
            if job["outcome"]:
                st.caption(OUTCOMES[job["outcome"]])
            if job["failures"]:
                with st.expander("最近失敗紀錄"):
                    for failure in job["failures"]:
                        st.text(f'{failure["recorded_at"]} · 第 {failure["attempt"]} 次 · {OUTCOMES[failure["reason"]]}')
            if status in ("queued", "running"):
                controls = st.columns(2)
                controls[0].button("更新進度", key=f"backtest_refresh_{run_id}")
                if controls[1].button("取消背景回測", key=f"backtest_cancel_{run_id}"):
                    request_simulation_rpc(account, "gvi_cancel_backtest_job", {"p_job": str(UUID(job["id"]))})
                    st.rerun()
                return
            if status == "completed":
                return
        with st.form(f"backtest_submit_{run_id}"):
            high_priority = st.checkbox("優先排程")
            submitted = st.form_submit_button("重新排入背景回測" if job else "排入背景回測")
        if submitted:
            request_simulation_rpc(account, "gvi_enqueue_backtest_job", {
                "p_run": run_id, "p_priority": int(high_priority), "p_retry": job is not None,
            })
            st.rerun()
    except (AttributeError, KeyError, TypeError, ValueError, ServiceReadError) as error:
        st.warning(failure_message(error, "目前無法操作背景回測。"))
