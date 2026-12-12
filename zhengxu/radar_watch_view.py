"""Member controls and evidence for scheduled three-radar observations."""

from dataclasses import replace
from datetime import date, datetime
from uuid import UUID

import streamlit as st

from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .radar_daily import radar_reference
from .radar_research import RADAR_NAMES, RADAR_VERSION, capture_radar
from .radar_risk import RiskFinding
from .simulation_api import request_simulation_rpc


CRITERIA = dict(zip(("gvi","momentum","qarp"),RADAR_NAMES,strict=True))


def _criteria(values):
    if (not isinstance(values,list) or not values
            or any(not isinstance(value,str) or value not in CRITERIA for value in values)
            or len(set(values))!=len(values)):
        raise ServiceReadError()
    return values


def render_radar_watches(account):
    if not account or not feature_enabled("GVI_RADAR_WATCH"):
        return
    scope = AccountScope.from_session(account)
    if scope.cloud_id is None:
        return
    if st.session_state.get("radar_watch_owner") != scope:
        for key in tuple(st.session_state):
            if key.startswith("radar_watch_"):
                del st.session_state[key]
        st.session_state["radar_watch_owner"] = scope
    with st.expander("背景觀察提醒"):
        try:
            records = request_simulation_rpc(account,"gvi_radar_watches",{})
            if not isinstance(records,list):
                raise ServiceReadError()
            watches = {radar_reference(record["symbol"])[0]:_criteria(record["criteria"]) for record in records}
        except (KeyError,TypeError,ValueError,ServiceReadError) as error:
            st.warning(failure_message(error,"目前無法讀取背景觀察清單。"))
            return

        st.caption("每帳號最多 10 檔。以已收盤的研究用日線查核，每檔使用各自選定的原雷達條件。")
        selected = st.selectbox("觀察清單",("",*watches),format_func=lambda value:value or "新增觀察",
                                key="radar_watch_selected")
        with st.form(key=f"radar_watch_form_{selected}"):
            symbol = selected or st.text_input("股票代碼",placeholder="2330.TW 或 AAPL",key="radar_watch_symbol")
            chosen = st.multiselect("符合下列所選條件時提醒",tuple(CRITERIA),default=watches.get(selected,[]),
                                    format_func=CRITERIA.__getitem__,key=f"radar_watch_criteria_{selected}")
            save = st.form_submit_button("儲存觀察條件")
            remove = st.form_submit_button("停止觀察") if selected else False
        if not save and not remove:
            return
        if save and not chosen:
            st.warning("請選擇至少一項三雷達條件。")
            return
        try:
            name,*_ = radar_reference(symbol)
            criteria = [] if remove else _criteria(chosen)
            reply = request_simulation_rpc(account,"gvi_set_radar_watch",{"p_symbol":name,"p_criteria":criteria})
            if reply is not bool(criteria):
                raise ServiceReadError()
        except (ValueError,ServiceReadError) as error:
            st.warning(failure_message(error,"請核對股票代碼、所選條件與觀察名額。"))
        else:
            st.rerun()


def render_radar_watch_alert(account, event_key):
    try:
        prefix,_,key = event_key.partition(":")
        if prefix!="radar-watch":
            raise ValueError()
        stored = request_simulation_rpc(account,"gvi_radar_watch_alert",{"p_alert":str(UUID(key))})
        if not isinstance(stored,dict):
            raise ServiceReadError()
        evidence = stored["evidence"]
        if evidence["version"]!=RADAR_VERSION:
            raise ValueError()
        chosen = _criteria(stored["criteria"])
        findings = tuple(RiskFinding(item["category"],item["reason"],item["source"])
                         for item in evidence["findings"])
        values = tuple(None if evidence[field] is None else float(evidence[field])
                       for field in ("gvi","momentum","fcf","peg"))
        observed_at = datetime.fromisoformat(stored["observed_at"])
        day = date.fromisoformat(stored["trading_day"])
        result = capture_radar(stored["symbol"],"1日",day.isoformat(),
                               tuple(name in chosen for name in CRITERIA),values,findings)
        result = replace(result,observed_at=observed_at.isoformat())
        labels = dict(book_value="每股淨值",roe="股東權益報酬率",free_cash_flow="自由現金流",peg="PEG")
        sources = [f"{label} · {value}" for name,label in labels.items()
                   if (value:=evidence["sources"].get(name))]
        source_caption = " ／ ".join([evidence["source"],*sources])
    except (AttributeError,KeyError,TypeError,ValueError,ServiceReadError) as error:
        st.warning(failure_message(error,"目前無法讀取此通知的原始證據。"))
        return

    st.text(result.evidence_text())
    st.caption(source_caption)
    if feature_enabled("GVI_RADAR_WORKFLOW"):
        from .radar_view import _open_workflow_from_radar

        st.button("接續至研究工作流",key=f"radar_watch_handoff_{key}",on_click=_open_workflow_from_radar,
                  args=(AccountScope.from_session(account),result))
