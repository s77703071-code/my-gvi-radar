"""Review dated broker availability evidence in the Super Admin workspace."""

from datetime import datetime
from hashlib import sha256
from uuid import UUID, uuid4

import streamlit as st

from .competition_borrow_import import BORROW_IMPORT_COLUMNS, verified_contest_borrow
from .foundation import AccountScope, ServiceReadError, failure_message
from .official_close import TAIPEI
from .simulation_api import request_simulation_rpc


STATE_KEY = "workbench_competition_borrow_import"


def _submit(account,state):
    payload = state["pending"]
    try:
        response = request_simulation_rpc(account,"gvi_save_short_borrow_import",payload)
        if response != {"import_id":payload["p_import"],"reviewed":len(payload["p_items"])}:
            raise ServiceReadError()
    except ValueError as error:
        state.update(pending=None,message=("warning",str(error)))
    except (ServiceReadError,RuntimeError) as error:
        state["message"] = ("warning",failure_message(error,"暫時無法核對是否封存。重試使用相同的匯入識別。"))
    else:
        state.update(pending=None,message=("success","已封存已核對的模擬券源資料。"))
    st.rerun()


def _event_options(rows):
    if not isinstance(rows,list):
        raise ServiceReadError()
    events = {}
    for row in rows:
        try:
            identifier = str(UUID(row["id"]))
            if not isinstance(row["name"],str) or not isinstance(row["symbols"],list):
                raise ValueError()
            events[identifier] = row
        except (KeyError,TypeError,ValueError) as error:
            raise ServiceReadError() from error
    return events


def render_competition_borrow_import(account):
    st.subheader("模擬券源查核")
    st.caption("核對當日券商可用股數及證交所限制。台北 13:30 前封存；原始文件由管理員保管。")
    scope = AccountScope.from_session(account)
    state = st.session_state.get(STATE_KEY)
    if state is None or state["owner"]!=scope:
        state = {"owner":scope,"pending":None,"draft":None}
        st.session_state[STATE_KEY] = state
    if notice := state.pop("message",None):
        getattr(st,notice[0])(notice[1])
    if state["pending"] is not None:
        if st.button("重試相同券源封存",key=f"{STATE_KEY}_retry"):
            _submit(account,state)
        return
    try:
        events = _event_options(request_simulation_rpc(account,"gvi_open_short_borrow_imports",{}))
    except (ServiceReadError,RuntimeError) as error:
        st.warning(failure_message(error,"目前無法查詢可封存券源的賽事。"))
        return
    if not events:
        st.info("目前沒有在收件時段內的空單賽事。")
        return
    event = st.selectbox("需要核對券源的賽事",tuple(events),format_func=lambda key:events[key]["name"],
                         key=f"{STATE_KEY}_event")
    st.caption("CSV 欄位 " + "、".join(BORROW_IMPORT_COLUMNS) + "。")
    st.caption("日期用 YYYY-MM-DD，時間附時區（例如 +08:00），股數用整數，費率填百分比數字，現金補償填 yes 或 no。")
    document = st.file_uploader("券商券源 CSV",type=["csv"],key=f"{STATE_KEY}_document")
    if state["draft"] and (
        document is None or state["draft"]["p_event"] != event
        or state["draft"]["p_sha256"] != sha256(document.getbuffer()).hexdigest()
    ):
        state["draft"] = None
    if st.button("核對證交所限制",disabled=document is None,key=f"{STATE_KEY}_check"):
        state["draft"] = None
        try:
            digest,items = verified_contest_borrow(document.getvalue(),datetime.now(TAIPEI),events[event]["symbols"])
        except ValueError as error:
            st.warning(str(error))
        else:
            state["draft"] = {"p_event":event,"p_import":str(uuid4()),"p_sha256":digest,"p_items":items}
    draft = state["draft"]
    if not draft:
        return
    st.dataframe([{"標的":item["symbol"],"券商可用股數":item["borrow_shares"],"市場上限":item["market_limit"],
                   "年化費率（%）":item["annual_rate_pct"],"有效時間":item["valid_through"],
                   "現金補償": "支援" if item["cash_compensation_supported"] else "不支援",
                   "限額報表日期":item["limit_report_day"]}
                  for item in draft["p_items"]],hide_index=True,width="stretch")
    st.caption(f"已核對檔案 SHA-256 {draft['p_sha256']}。")
    confirmed = st.checkbox("已核對券商原件、使用授權及券源有效期間",key=f"{STATE_KEY}_verified_{draft['p_import']}")
    if st.button("封存已核對券源",disabled=not confirmed,key=f"{STATE_KEY}_save"):
        state["pending"],state["draft"] = (draft|{"p_reviewed":True}),None
        _submit(account,state)
