"""Read an owner's AI decision audit and require explicit approval where configured."""

import streamlit as st

from .foundation import ServiceReadError, failure_message, feature_enabled
from .simulation_api import request_simulation_rpc


LABELS = {"queued": "待處理", "working": "執行中", "analysis": "僅供分析", "approval": "待人工核准",
          "hold": "觀望", "declined": "已拒絕", "executed": "已模擬成交", "rejected": "遭風控拒絕",
          "failed": "工作未完成"}
ACTIONS = {"buy": "買進", "sell": "賣出", "hold": "觀望", "short": "模擬借券賣出", "cover": "模擬空單買回"}


def _review(account, event_id, job_id, approve):
    try:
        result = request_simulation_rpc(account, "gvi_review_competition_ai_job", {
            "p_event": event_id, "p_job": job_id, "p_approve": approve,
        })
        if result not in ("executed", "rejected", "declined"):
            raise ServiceReadError()
    except ValueError as error:
        st.warning(str(error))
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法確認審核結果。可重新整理後查閱原委託。"))
    else:
        st.rerun()


def render_contest_ai(account, event):
    if (not feature_enabled("GVI_COMPETITION_AI") or event["kind"] != "trading"
            or not (event["my_entry"] or {}).get("qualified")):
        return
    st.subheader("我的競賽 AI 決策")
    try:
        jobs = request_simulation_rpc(account, "gvi_my_competition_ai_jobs", {"p_event": event["id"]})
        if not isinstance(jobs, list) or any(not isinstance(job, dict) for job in jobs):
            raise ServiceReadError()
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法讀取競賽 AI 決策紀錄。"))
        return
    if not jobs:
        st.info("本賽事尚無 AI 決策。")
        return
    for job in jobs:
        with st.expander(f"{job['symbol']} · {job['trading_day']} · {LABELS[job['status']]}"):
            st.text(f"模型 {job['model']} · 規則版本 {job['rule_version']}")
            quote = job["evidence"]
            st.text(f"正式收盤 {quote['price']} · {quote['source']} · 取得於 {quote['observed_at']}")
            if job["action"] is not None:
                st.text(f"模型決策 {ACTIONS[job['action']]} · {job['shares']:,} 股")
            if job["status"] == "approval" and job["ai_mode"] == "approval":
                if event["state"] != "running":
                    st.caption("賽事已結束，未核准的委託不會成交。")
                    continue
                yes, no = st.columns(2)
                if yes.button("核准這筆模擬委託", key=f"workbench_ai_approve_{job['id']}"):
                    _review(account, event["id"], job["id"], True)
                if no.button("拒絕這筆委託", key=f"workbench_ai_decline_{job['id']}"):
                    _review(account, event["id"], job["id"], False)
def render_contest_pick_ai(account,event):
    if (not feature_enabled("GVI_COMPETITION_PICK_AI") or event["kind"]!="stock_pick"
            or not (event["my_entry"] or {}).get("qualified")):
        return
    with st.expander("本場選股 AI 與授權"):
        try:
            result = request_simulation_rpc(account,"gvi_my_competition_pick_ai",{"p_event":event["id"]})
            if result is None:
                st.info("目前尚無足夠的已驗證收盤資料或未取得模型結果。")
                return
            labels = {"queued":"待執行","working":"處理中","analysis":"分析結果","approval":"待本人確認",
                      "submitted":"已提交","declined":"本人拒絕","rejected":"未通過賽規","failed":"未完成"}
            st.caption(f"模型 {result['model']} · 賽規 {result['rule_version']} · 證據截至 {result['cutoff']}")
            st.write(labels[result["status"]])
            if result["symbols"]:
                st.text("、".join(result["symbols"]))
            if (result["status"]=="approval" and event["can_pick"] and not event["my_picks"]):
                first, second = st.columns(2)
                key = f"workbench_pick_ai_{result['id']}"
                approve = first.button("確認此 AI 名單",key=key+"_yes")
                decline = second.button("拒絕此 AI 名單",key=key+"_no")
                if approve or decline:
                    outcome = request_simulation_rpc(account,"gvi_review_competition_pick_ai",{
                        "p_event":event["id"],"p_job":result["id"],"p_approve":approve,
                    })
                    if outcome not in ("submitted","declined"):
                        raise ServiceReadError()
                    st.rerun()
        except (KeyError,TypeError,ValueError,ServiceReadError,RuntimeError) as error:
            st.warning(failure_message(error,"目前無法確認選股 AI 或已超過可操作時間。"))
