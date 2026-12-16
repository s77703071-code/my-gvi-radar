"""Admin controls for the server-owned module access policy."""

from uuid import UUID, uuid4

import streamlit as st

from .admin_mfa_view import render_admin_mfa
from .guest_chart_access import render_guest_policy
from .foundation import AccountScope, ServiceReadError, feature_enabled
from .module_registry import COMMUNITY, COMPETITION, EDUCATION, HISTORICAL_REPLAY, MEMBER_STORE, PAPER_TRADING, TRADE_JOURNAL
from .simulation_api import request_simulation_rpc


MODULES = {
    "paper": PAPER_TRADING, "competition": COMPETITION, "replay": HISTORICAL_REPLAY,
    "trade_journal": TRADE_JOURNAL, "education": EDUCATION, "community": COMMUNITY,
    "member_store": MEMBER_STORE, "notifications": "通知中心",
}
ROUTES = {label: key for key, label in MODULES.items()}
STATE = "platform_access_management"


def read_access(account):
    if not feature_enabled("GVI_PLATFORM_MODULE_ACCESS") or AccountScope.from_session(account).cloud_id is None:
        return None
    try:
        data = request_simulation_rpc(account, "gvi_platform_module_access", {})
    except (ValueError, ServiceReadError, RuntimeError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("modules"), dict):
        return {}
    return data


def show_if_allowed(data, module):
    if data is None or data.get("modules", {}).get(module) is True:
        return True
    st.info("此帳號目前無法使用這個模組。" if data else "暫時無法核對模組權限。")
    return False


def _send(account, state):
    pending = state["pending"]
    try:
        result = request_simulation_rpc(account, "gvi_platform_change_access", pending)
        if (not isinstance(result, dict) or result.get("operation") != pending["p_operation"]
                or type(result.get("accepted")) is not bool):
            raise ServiceReadError()
    except ValueError:
        state.update(pending=None, status="請核對模組、帳號識別與變更原因。")
    except (ServiceReadError, RuntimeError):
        state["status"] = "暫時無法確認結果。可重送同一筆變更。"
    else:
        state.update(pending=None, status="已保存變更。" if result["accepted"] else "未通過後端授權。")
    st.rerun()


def render_platform_access(account, data):
    st.title("模組權限管理")
    scope = AccountScope.from_session(account)
    state = st.session_state.get(STATE)
    if state is None or state["owner"] != scope:
        state = {"owner": scope, "pending": None}
        st.session_state[STATE] = state
    if state.get("status"):
        st.info(state.pop("status"))
    if data.get("mfa") is not True:
        render_admin_mfa(account)
        return
    if state["pending"]:
        if st.button("重送同一筆變更"):
            _send(account, state)
        return
    is_super = isinstance(data.get("global"), dict)
    delegated = [(row["module"], row["member_id"]) for row in data.get("delegated", [])
                 if row["module"] in MODULES]
    if not is_super and not delegated:
        st.info("目前沒有可管理的會員權限。")
        return
    actions = {"global": "全域開關", "member": "個別帳號", "delegate": "個別委派"}
    action = st.radio("管理項目", tuple(actions) if is_super else ("member",), format_func=actions.get, horizontal=True)
    if is_super:
        module = st.selectbox("模組", tuple(MODULES), format_func=MODULES.get)
        st.caption("目前全域開啟" if data["global"].get(module) else "目前全域關閉")
        target = st.text_input("會員帳號識別碼") if action != "global" else None
    else:
        module, target = st.selectbox("已獲委派的會員與模組", delegated,
                                      format_func=lambda item: f"{MODULES[item[0]]} · {item[1]}")
    delegate = st.text_input("委派管理員帳號識別碼") if action == "delegate" else None
    with st.form("platform_access_change"):
        allow = st.radio("設定", (False, True), format_func=lambda value: "允許" if value else "關閉或撤銷", horizontal=True)
        reason = st.text_area("變更原因", max_chars=500)
        confirmed = st.checkbox("我已核對帳號、模組及影響範圍")
        submit = st.form_submit_button("送出變更")
    if submit:
        if not confirmed or not reason.strip():
            st.warning("請確認影響範圍並填寫原因。")
            return
        try:
            member_id = str(UUID(target.strip())) if target is not None else None
            delegate_id = str(UUID(delegate.strip())) if delegate is not None else None
        except ValueError:
            st.warning("請填寫有效的帳號識別碼。")
            return
        state["pending"] = {"p_operation": str(uuid4()), "p_module": module, "p_action": action,
                            "p_member": member_id, "p_delegate": delegate_id, "p_enabled": allow, "p_reason": reason}
        _send(account, state)
    if is_super:
        if feature_enabled("GVI_GUEST_CHART_ONLY"):
            render_guest_policy(account,data)
        with st.expander("最近的權限稽核"):
            if st.checkbox("載入最近 50 筆權限紀錄"):
                try:
                    rows = request_simulation_rpc(account, "gvi_platform_access_audit", {})
                except (ValueError, ServiceReadError, RuntimeError):
                    st.warning("暫時無法讀取權限紀錄。")
                else:
                    st.dataframe(rows, hide_index=True)
