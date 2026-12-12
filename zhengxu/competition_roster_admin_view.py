"""Manage AI participants before the published registration cutoff."""

from uuid import UUID, uuid4

import streamlit as st

from .foundation import AccountScope, ServiceReadError, failure_message
from .simulation_api import request_simulation_rpc


STATE = "workbench_contest_bot_admin"


def _submit(account,state):
    try:
        response = request_simulation_rpc(account,"gvi_manage_competition_bot",state["pending"])
        if not isinstance(response,str):
            raise ServiceReadError()
        UUID(response)
    except ValueError:
        state.update(pending=None,note=("warning","請核對報名時間、隊伍與 AI 名額。"))
    except (ServiceReadError,RuntimeError) as error:
        state["note"] = ("warning",failure_message(error,"目前無法確認，重試會保留原操作。"))
    else:
        state.update(pending=None,note=("success","已記錄 AI 名單調整。"))
    st.rerun()


def render_bot_roster(account):
    st.subheader("管理 AI 名單")
    owner = AccountScope.from_session(account)
    state = st.session_state.get(STATE)
    if not state or state["owner"]!=owner:
        state = {"owner":owner,"pending":None}
        st.session_state[STATE] = state
    note = state.pop("note",None)
    if note:
        (st.success if note[0]=="success" else st.warning)(note[1])
    if state["pending"]:
        if st.button("重試相同名單操作",key="workbench_bot_admin_retry"):
            _submit(account,state)
        return
    try:
        rows = request_simulation_rpc(account,"gvi_competition_bot_roster",{})
        if not isinstance(rows,list):
            raise ServiceReadError()
    except (ServiceReadError,RuntimeError) as error:
        st.warning(failure_message(error,"目前無法讀取賽務名單。"))
        return
    if not rows:
        st.info("目前沒有在報名期間且已設定 AI 名額與模型的賽事。")
        return
    by_id = {event["id"]:event for event in rows}
    event_id = st.selectbox("可調整的賽事",tuple(by_id),format_func=lambda key:by_id[key]["name"])
    event = by_id[event_id]
    st.caption(f"模型 {event['model']} · 報名截止 {event['deadline']} · 已使用 {len(event['bots'])}／{event['slots']} 個 AI 名額")
    actions = {"add":"加入 AI","remove":"移除 AI"}
    if not event["bots"]:
        actions.pop("remove")
    if len(event["bots"])>=event["slots"]:
        actions.pop("add")
    action = st.radio("名單操作",tuple(actions),horizontal=True,format_func=actions.get,key=f"workbench_bot_action_{event_id}")
    bot = team = name = None
    with st.form(f"workbench_manage_bot_{event_id}_{action}"):
        if action=="add":
            teams = {row["id"]:row for row in event["teams"] if row["size"]<event["team_size"]}
            team = st.selectbox("加入現有隊伍（選填）",tuple(teams),index=None,
                format_func=lambda key:f"{teams[key]['name']} · {teams[key]['size']}／{event['team_size']} 人")
            name = st.text_input("新隊伍名稱（未選現有隊伍時填寫）",max_chars=60).strip()
        else:
            bots = {row["key"]:row for row in event["bots"]}
            bot = st.selectbox("選擇要移除的 AI",tuple(bots),index=None,
                               format_func=lambda key:f"{bots[key]['team']} · {key[:8]}")
        reason = st.text_input("調整原因",max_chars=500).strip()
        submitted = st.form_submit_button("確認名單調整")
    if submitted:
        if not reason or (action=="add" and bool(team)==bool(name)) or (action=="remove" and not bot):
            st.warning("請選擇單一隊伍或 AI 並填寫原因。")
            return
        state["pending"] = {"p_event":event_id,"p_operation":str(uuid4()),"p_action":action,
                            "p_team":team,"p_name":name or None,"p_bot":bot,"p_reason":reason}
        _submit(account,state)
