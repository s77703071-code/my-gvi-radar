"""Display a finalized leaderboard and the viewer's own audit evidence."""

import streamlit as st

from .competition_recap_view import render_competition_recap
from .foundation import ServiceReadError, failure_message, feature_enabled
from .simulation_api import request_simulation_rpc


PENDING = {
    "missing_evidence": "仍缺少可核對的行情或帳本資料，尚未發布排名。",
    "no_locked_scoring_policy": "本場沒有鎖定可執行的計分規則。",
    "no_execution_window": "本場未進入可執行的賽事期間。",
}


def _render_rewards(account, fields):
    if not feature_enabled("GVI_COMPETITION_REWARDS"):
        return
    try:
        state = request_simulation_rpc(account, "gvi_competition_reward_status", fields)
        if state["status"] == "issued":
            st.caption(f"已發放 {state['issued_count']} 筆權益。可在會員權益查閱自己的紀錄。")
        elif state["status"] == "available" and feature_enabled("GVI_COMPETITION_ADMIN"):
            allowed = request_simulation_rpc(account, "gvi_can_publish_competition", {})
            background = feature_enabled("GVI_COMPETITION_REWARDS_BACKGROUND")
            label = "確認由背景發放鎖定獎勵" if background else "發放鎖定的賽事獎勵"
            if allowed is not True or not st.button(label, key=f"workbench_award_{fields['p_event']}"):
                return
            if background:
                queued = request_simulation_rpc(account, "gvi_background_queue_competition_rewards", fields)
                if queued["status"] == "issued":
                    st.rerun()
                if queued["status"] != "queued" or not isinstance(queued.get("job_id"), str):
                    raise ServiceReadError()
                st.success("已交付背景發放，可在背景工作查看結果。")
            else:
                issue = request_simulation_rpc(account, "gvi_issue_competition_rewards", fields)
                if not isinstance(issue.get("issued_count"), int):
                    raise ServiceReadError()
                st.rerun()
    except (KeyError, TypeError, ValueError, ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法核對獎勵發放狀態。"))


def render_contest_settlement(account, event):
    if not feature_enabled("GVI_COMPETITION_SETTLEMENT") or event["state"] != "ended":
        return
    st.subheader("賽後結算與排名")
    fields = {"p_event": event["id"]}
    try:
        data = request_simulation_rpc(account, "gvi_competition_settlement", fields)
        if not isinstance(data, dict) or data.get("status") not in ("pending", "settled"):
            raise ServiceReadError()
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法讀取賽後結算。"))
        return
    if data["status"] == "pending":
        st.info("本場排名待結算。")
        if feature_enabled("GVI_COMPETITION_ADMIN"):
            try:
                admin = request_simulation_rpc(account, "gvi_can_publish_competition", {})
                if admin is True and st.button("驗證並結算本場", key=f"workbench_settle_{event['id']}"):
                    outcome = request_simulation_rpc(account, "gvi_settle_competition_event", fields)
                    if outcome.get("status") == "settled":
                        st.rerun()
                    st.warning(PENDING.get(outcome.get("reason"), "結算證據需進一步核對。"))
            except (ValueError, ServiceReadError, RuntimeError) as error:
                st.warning(failure_message(error, "目前無法完成結算。"))
        return
    st.caption(f"賽規版本 {data['rule_version']} · 結算時間 {data['recorded_at']}")
    if data["ranks"]:
        st.dataframe(data["ranks"], hide_index=True, width="stretch", column_config={
            "rank": "名次", "team": "隊伍", "score": "分數",
        })
    else:
        st.info("本場無符合評分資格的隊伍。")
    result = data["my_result"]
    if result is not None:
        with st.expander("我的估值與成本依據"):
            if result["status"] == "not_submitted":
                st.info("本場沒有提交完整選股名單。")
            else:
                marks = result["marks"]
                st.text(f"報酬 {result['return_pct']}% · 最大回撤 {result['max_drawdown_pct']}% · "
                        f"波動 {result['volatility_pct']}% · 成本 {result['cost_pct']}%")
                st.dataframe([{"日期": item["day"], "估值": item["equity"]} for item in marks],
                             hide_index=True, width="stretch")
                st.json(marks, expanded=False)
    with st.expander("鎖定的計分規則"):
        st.json(data["policy"], expanded=False)
    if result is not None and feature_enabled("GVI_COMPETITION_RECAP"):
        render_competition_recap(account,event)
    _render_rewards(account, fields)
