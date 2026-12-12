"""Member controls and evidence for scheduled public-quote research."""

from uuid import UUID

import streamlit as st

from .foundation import ServiceReadError, failure_message
from .local_research_view import show_imported_analysis
from .simulation_api import request_simulation_rpc


STATUS = {"queued":"等待背景工作","running":"正在解讀","completed":"已完成",
          "failed":"解讀未完成","cancelled":"已取消"}
PROVIDERS = {"gemini-background":"背景 Gemini"}


def read_background_jobs(account, job=None):
    rows = request_simulation_rpc(account,"gvi_research_ai_jobs",{} if job is None else {"p_job":str(UUID(job))})
    if not isinstance(rows,list) or any(not isinstance(row,dict) or row.get("state") not in STATUS for row in rows):
        raise ServiceReadError()
    return rows


def _show_result(job):
    quote,result = job["quote"],job["result"]
    st.caption(f"{quote['symbol']} · {quote['day']} · {quote['source']} · {quote['currency']} {quote['price']}")
    show_imported_analysis({**result,"provider":"gemini-background"},labels=PROVIDERS,context="待覆核")


def render_background_research_controls(account, run_id, job):
    try:
        if job is None:
            st.caption("背景 Gemini 使用同一研究日的共用正式收盤，完成後送出站內通知。")
            if st.button("排入背景 Gemini 解讀",key=f"background_ai_submit_{run_id}"):
                reply = request_simulation_rpc(account,"gvi_submit_research_ai_job",{"p_run":run_id})
                str(UUID(reply))
                st.rerun()
            return

        state = job["state"]
        st.caption(f"背景 Gemini · {STATUS[state]}")
        if state=="completed":
            _show_result(job)
        elif state in ("queued","running"):
            actions = st.columns(2)
            if actions[0].button("重新查詢",key=f"background_ai_refresh_{run_id}"):
                st.rerun()
            if actions[1].button("取消背景解讀",key=f"background_ai_cancel_{run_id}"):
                request_simulation_rpc(account,"gvi_cancel_research_ai_job",{"p_job":job["id"]})
                st.rerun()
    except (AttributeError,KeyError,TypeError,ValueError,ServiceReadError) as error:
        st.warning(failure_message(error,"目前無法操作背景 Gemini。請核對對應的共用正式收盤資料。"))


def render_background_research_result(account, event_key):
    try:
        prefix,_,identifier = event_key.partition(":")
        if prefix!="research-ai-job":
            raise ValueError()
        entries = read_background_jobs(account,identifier)
        if len(entries)!=1 or entries[0]["state"]!="completed":
            raise ServiceReadError()
        run_id = str(UUID(entries[0]["run_id"]))
        _show_result(entries[0])
    except (AttributeError,KeyError,TypeError,ValueError,ServiceReadError) as error:
        st.warning(failure_message(error,"目前無法讀取這筆背景解讀。"))
        return None
    return run_id
