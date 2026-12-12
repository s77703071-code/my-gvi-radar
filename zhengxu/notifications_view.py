"""Account-scoped inbox for recorded events."""

from datetime import datetime
from uuid import UUID

import streamlit as st

from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .hedge_grid_watch_view import render_hedge_watch_alert
from .module_registry import BACKTEST, COMMUNITY, COMPETITION, MEMBER_BENEFITS, PORTFOLIO, RADAR
from .official_close import TAIPEI
from .radar_watch_view import render_radar_watch_alert
from .research_ai_job_view import render_background_research_result
from .research_workflow_view import render_research_journal
from .simulation_api import request_simulation_rpc
from .strategy_watch_view import render_strategy_watch_alert


DESTINATIONS = {
    "community": (COMMUNITY, "GVI_COMMUNITY"),
    "competition": (COMPETITION, "GVI_SIMULATION_COMPETITION"),
    "benefits": (MEMBER_BENEFITS, "GVI_MEMBER_BENEFITS"),
    "portfolio": (PORTFOLIO, "GVI_PORTFOLIO_RISK_WATCH"),
    "radar_watch": (RADAR, "GVI_RADAR_WATCH"),
    "strategy_watch": (BACKTEST, "GVI_STRATEGY_WATCH"),
}


def _render_risk_watch(account):
    if not feature_enabled("GVI_PORTFOLIO_RISK_WATCH"):
        return
    with st.expander("雲端投資組合風控提醒"):
        try:
            status = request_simulation_rpc(account, "gvi_portfolio_risk_watch", {})
            available, subscribed = status["available"], status["subscribed"]
            if type(available) is not bool or type(subscribed) is not bool:
                raise ServiceReadError()
            if available or subscribed:
                st.caption("依雲端帳本與已儲存門檻，提醒現金不足、資產配置偏離或快照回撤上升。")
                label = "停止提醒" if subscribed else "啟用提醒"
                if st.button(label, key="workbench_portfolio_risk_subscription"):
                    desired = not subscribed
                    changed = request_simulation_rpc(account, "gvi_set_portfolio_risk_watch",
                                                     {"p_subscribed": desired})
                    if changed is not desired:
                        raise ServiceReadError()
                    st.rerun()
            else:
                st.info("此帳號目前無法啟用雲端投資組合風控提醒。")
        except (KeyError, TypeError, ServiceReadError, RuntimeError) as error:
            st.warning(failure_message(error, "目前無法核對投資組合風控提醒。"))


def render_notifications(account, navigate):
    st.subheader("通知中心")
    scope = AccountScope.from_session(account)
    if st.session_state.get("workbench_inbox_owner") != scope:
        for key in ("workbench_inbox_filter", "workbench_inbox_event"):
            st.session_state.pop(key, None)
        st.session_state["workbench_inbox_owner"] = scope
    _render_risk_watch(account)
    try:
        records = request_simulation_rpc(account, "gvi_notification_inbox", {})
        if not isinstance(records, list):
            raise ServiceReadError()
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法讀取通知。"))
        return
    unread = st.toggle("只看未讀", key="workbench_inbox_filter")
    items = {entry["event_key"]: entry for entry in records if not unread or not entry["read_at"]}
    if not items:
        st.info("目前沒有未讀通知。" if unread else "目前沒有通知。")
        return
    key = st.selectbox(
        "最近 50 筆通知", tuple(items), key="workbench_inbox_event",
        format_func=lambda item: ("系統維護 · " if items[item].get("kind") == "maintenance" else "")
            + items[item]["title"] + (" · 未讀" if not items[item]["read_at"] else ""),
    )
    record = items[key]
    happened = datetime.fromisoformat(record["occurred_at"]).astimezone(TAIPEI)
    st.caption(happened.strftime("%Y-%m-%d %H:%M（台北）"))
    st.text(record["detail"])
    mark, link = st.columns(2)
    destination = DESTINATIONS.get(record["destination"])
    if destination and feature_enabled(destination[1]):
        link.button("開啟相關模組", key="workbench_inbox_link", on_click=navigate, args=(destination[0],))
    if record["destination"] == "research" and feature_enabled("GVI_RESEARCH_JOURNAL"):
        if link.toggle("查看原始研究日誌", key=f"workbench_inbox_source_{key}"):
            try:
                run_id = str(UUID(key.partition(":")[2]))
            except ValueError:
                st.warning("通知缺少有效的研究紀錄。")
            else:
                render_research_journal(account, run_id)
    if record["destination"] == "radar_watch" and feature_enabled("GVI_RADAR_WATCH"):
        if link.toggle("查看三雷達證據", key=f"workbench_inbox_source_{key}"):
            render_radar_watch_alert(account, key)
    if record["destination"] == "strategy_watch" and feature_enabled("GVI_STRATEGY_WATCH"):
        if link.toggle("查看均線證據", key=f"workbench_inbox_source_{key}"):
            render_strategy_watch_alert(account, key)
    if record["destination"] == "hedge_grid_watch" and feature_enabled("GVI_HEDGE_GRID_WATCH"):
        if link.toggle("查看對沖研究日誌",key=f"workbench_inbox_source_{key}"):
            try:
                run_id = render_hedge_watch_alert(account,key)
            except (RuntimeError,ServiceReadError,ValueError,TypeError) as error:
                st.warning(failure_message(error,"暫時無法讀取此對沖通知。"))
            else:
                if run_id:
                    render_research_journal(account,run_id)
                else:
                    st.info("此巡檢通知目前無法讀取。")
    if record["destination"] == "research_ai_job" and feature_enabled("GVI_RESEARCH_AI_JOBS"):
        if link.toggle("查看背景解讀", key=f"workbench_inbox_source_{key}"):
            run_id = render_background_research_result(account,key)
            if run_id and feature_enabled("GVI_RESEARCH_JOURNAL") and st.toggle(
                "查看原研究日誌",key=f"workbench_inbox_journal_{key}"
            ):
                render_research_journal(account,run_id)
    if not record["read_at"] and mark.button("標為已讀", key="workbench_inbox_read"):
        try:
            if request_simulation_rpc(account, "gvi_notification_mark_read", {"p_key": key}) is not True:
                raise ServiceReadError()
        except (ValueError, ServiceReadError, RuntimeError) as error:
            st.warning(failure_message(error, "目前無法確認已讀，請重試。"))
        else:
            st.rerun()
