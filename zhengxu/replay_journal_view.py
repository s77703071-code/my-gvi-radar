"""Save or review immutable historical training snapshots."""

import json
from uuid import UUID

import streamlit as st

from .foundation import AccountScope, ServiceReadError, failure_message
from .simulation_api import request_simulation_rpc


def save_replay_snapshot(account,document):
    snapshot = json.loads(document)
    if len(document)>1_400_000:
        raise ValueError("這筆資料超出雲端日誌上限，仍可下載完整 JSON。")
    result = request_simulation_rpc(account,"gvi_replay_save_journal",{"p_snapshot":snapshot})
    if not isinstance(result,str):
        raise ServiceReadError()
    try:
        return str(UUID(result))
    except ValueError as error:
        raise ServiceReadError() from error


def render_saved_replays(account):
    owner = AccountScope.from_session(account)
    if owner.cloud_id is None:
        return
    with st.expander("已保存的歷史重播"):
        page = st.number_input("歷史重播頁碼",1,1001,1,step=1,key="workbench_replay_journal_page")
        try:
            rows = request_simulation_rpc(account,"gvi_replay_list_journals",{"p_page":page-1})
            if not isinstance(rows,list):
                raise ServiceReadError()
        except (ValueError,ServiceReadError,RuntimeError) as error:
            st.warning(failure_message(error,"目前無法讀取已保存的重播。"))
            return
        if not rows:
            st.info("本頁沒有已保存的重播。")
            return
        by_id = {row["id"]:row for row in rows}
        selected = st.selectbox("保存紀錄",tuple(by_id),index=None,format_func=lambda key:(
            f"{by_id[key]['symbol']} · 重播至 {by_id[key]['observed_on']} · {by_id[key]['saved_at']}"
        ),key="workbench_replay_journal_id")
        if selected is None:
            return
        try:
            data = request_simulation_rpc(account,"gvi_replay_read_journal",{"p_id":selected})
            if not isinstance(data,dict) or data.get("environment")!="historical_replay":
                raise ServiceReadError()
        except (ValueError,ServiceReadError,RuntimeError) as error:
            st.warning(failure_message(error,"目前無法開啟選定的重播紀錄。"))
            return
        st.text(f"{data['symbol']} · {data.get('source','來源未記錄')} · 資料至 {data['last_observed_on']}")
        if data.get("review"):
            st.text(str(data["review"]))
        st.caption("歷史重播快照 · " + ("已完成" if data.get("completed") else "進行中保存"))
        st.download_button("下載保存的重播 JSON",json.dumps(data,ensure_ascii=False,default=str,indent=2),
                           file_name=f"historical-replay-{selected}.json",mime="application/json",
                           key="workbench_replay_journal_download")
