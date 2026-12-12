"""Manage periodic jobs with the existing Super Admin authorization."""

import streamlit as st

from .foundation import ServiceReadError, failure_message, feature_enabled
from .simulation_api import request_simulation_rpc


JOB_NAMES = {"competition_lifecycle":"競賽賽程","competition_settlement":"競賽結算",
             "competition_rewards":"競賽獎勵","points_expiry":"點數到期","official_close":"正式收盤價"}
STATES = {"queued":"待執行","running":"已領取","succeeded":"完成","failed":"失敗",
          "timed_out":"逾時","cancelled":"已取消"}
OUTCOMES = {"no_official_close":"該日暫無正式收盤價","quote_source_unavailable":"行情來源暫時無法讀取",
            "quote_schedule_paused":"收盤價排程停用"}
WORKER_NAMES = {
    "portfolio-risk": "投資組合風控", "radar-watch": "三雷達與策略提醒",
    "research-ai": "背景 Gemini", "edgar-financials": "SEC 財報",
    "taiwan-financials": "臺灣財報", "backtest": "背景回測",
}
WORKER_STATUSES = {"succeeded":"完成","idle":"本輪無工作","waiting_data":"等待資料或來源","failed":"失敗",None:"未收到回報"}


def can_manage_background(account):
    try:
        return request_simulation_rpc(account,"gvi_can_publish_competition",{}) is True
    except (ServiceReadError, RuntimeError):
        return False


def _render_worker_telemetry(account):
    try:
        records = request_simulation_rpc(account,"gvi_worker_telemetry",{})
        if not isinstance(records,list):
            raise ServiceReadError()
        rows = [{
            "工作":WORKER_NAMES[item["name"]],"最近狀態":WORKER_STATUSES[item["status"]],
            "最近回報":item["last_check_at"],"最近成功":item["last_success_at"],
            "最近處理筆數":item["items"],"累計完成":item["success_runs"],
            "累計等待資料":item["unavailable_runs"],"累計失敗":item["failed_runs"],
        } for item in records]
    except (KeyError,TypeError,ServiceReadError,RuntimeError) as error:
        st.warning(failure_message(error,"目前無法讀取新背景工作摘要。"))
        return
    st.subheader("背景資料、提醒與研究")
    st.dataframe(rows,hide_index=True,width="stretch")


def _render_operations(account):
    try:
        health = request_simulation_rpc(account,"gvi_operations_summary",{})
        queue, market, storage, ledger = (health[key] for key in ("queue","market","storage","simulation_ledger"))
    except (KeyError, TypeError, ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error,"目前無法讀取系統監控。"))
        return
    st.caption(f"查核時間 {health['checked_at']} · 失敗與逾時統計最近 24 小時")
    first, second, third, fourth = st.columns(4)
    first.metric("待執行",queue["ready"])
    second.metric("已逾時未回收",queue["expired_leases"])
    third.metric("受監控權限異常",health["unexpected_grants"])
    fourth.metric("資料庫用量",f"{storage['database_bytes'] / 1024**2:,.1f} MiB" if storage else "查無資料")
    if storage:
        st.caption(f"資料庫死鎖累計 {storage['deadlocks']} · 統計起點 {storage['statistics_since'] or '未記錄'}")
    st.caption(f"最近成功工作 {queue['last_success'] or '未記錄'}")
    if feature_enabled("GVI_WORKER_TELEMETRY"):
        _render_worker_telemetry(account)
    if queue["recent_failures"]:
        st.dataframe([{"工作":JOB_NAMES.get(row["kind"],row["kind"]),
            "處理結果":OUTCOMES.get(row["code"],row["code"]),"發生次數":row["occurrences"],
            "最近一次":row["latest_at"]} for row in queue["recent_failures"]],hide_index=True)
    if market:
        st.subheader("正式收盤價來源")
        st.caption("背景更新已啟用" if market["enabled"] else "背景更新已停用")
        if market["symbols"]:
            st.dataframe([{"標的":row["symbol"],"資料日":row["trading_day"],"來源":row["source"],
                "取價時間":row["observed_at"],"最後查核":row["last_attempt_at"],
                "處理結果":OUTCOMES.get(row["last_attempt_code"],row["last_attempt_code"])}
                for row in market["symbols"]],hide_index=True)
    st.subheader("帳本一致性")
    st.caption(f"查核 {ledger['accounts_checked']} 個模擬帳本的現金。占樣本的差異數 {ledger['cash_mismatches']}。")
    if ledger["cash_mismatches"]:
        st.warning("現金與成交及獎勵加總有差異，請核對帳本紀錄。")
    st.subheader("競賽 AI")
    ai = health["competition_ai"]
    if ai is None:
        st.info("目前未接入競賽 AI 工作統計。")
    else:
        created, errors, failed = st.columns(3)
        created.metric("建立工作",ai["created"])
        errors.metric("來源錯誤工作",ai["provider_errors"])
        failed.metric("未完成工作",ai["failed"])


def render_background(account):
    st.title("背景工作")
    if feature_enabled("GVI_OPERATIONS_MONITORING"):
        area = st.radio("管理區段",("工作紀錄","系統監控"),horizontal=True,key="workbench_background_area")
        if area == "系統監控":
            _render_operations(account)
            return
    try:
        records = request_simulation_rpc(account,"gvi_background_job_status",{})
        if not isinstance(records,list):
            raise ServiceReadError()
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error,"目前無法讀取背景工作。"))
        return
    if not records:
        st.info("目前沒有背景工作紀錄。")
        return
    by_id = {row["id"]:row for row in records}
    selected = st.selectbox(
        "最近 50 筆工作",tuple(by_id),key="workbench_background_selected",
        format_func=lambda key: (
            f"{JOB_NAMES[by_id[key]['kind']]} · {STATES[by_id[key]['state']]} · {by_id[key]['slot']}"
        ),
    )
    job = by_id[selected]
    if job.get("event_id"):
        st.caption(f"賽事識別 {job['event_id']}")
    if job.get("symbol"):
        st.caption(job["symbol"])
    if job["attempts"]:
        st.dataframe([{"次數":attempt["attempt"],"狀態":STATES[attempt["state"]],
            "開始":attempt["started_at"],"結束":attempt["finished_at"],
            "處理數":attempt["affected"],"處理結果":OUTCOMES.get(attempt["failure_code"],attempt["failure_code"])}
            for attempt in job["attempts"]],hide_index=True)
    if job["state"] in ("queued","running"):
        st.caption("可取消排隊或已領取但尚未執行的工作。已執行的資料異動會保留。")
        confirm = st.checkbox("確認取消這一筆",key=f"workbench_background_confirm_{selected}")
        if st.button("取消背景工作",key=f"workbench_background_cancel_{selected}",disabled=not confirm):
            try:
                changed = request_simulation_rpc(account,"gvi_background_cancel_job",{"p_id":selected})
                if changed is not True:
                    st.warning("這筆工作已在執行或結束。請重新查看最新狀態。")
                    return
            except (ServiceReadError, RuntimeError) as error:
                st.warning(failure_message(error,"目前無法確認是否已取消，可再次查詢。"))
            else:
                st.rerun()
