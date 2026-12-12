"""Use the signed-in account's authenticator to unlock sensitive management."""

import re
from uuid import UUID

import streamlit as st

from .accounts import _supabase_auth_request
from .foundation import AccountScope, cloud_identifier


MFA_STATE = "platform_access_mfa"


def _verified_factors(account):
    result = _supabase_auth_request("user", access_token=account["access_token"], method="GET")
    if cloud_identifier(result.get("id")) != AccountScope.from_session(account).cloud_id:
        raise ValueError("Unexpected account")
    return {
        str(UUID(item["id"])): item.get("friendly_name") or "驗證器"
        for item in result.get("factors") or []
        if item["status"] == "verified" and item["factor_type"] == "totp"
    }


def _verify(account, factor, code):
    route = f"factors/{UUID(factor)}"
    token = account["access_token"]
    check = _supabase_auth_request(f"{route}/challenge", {}, access_token=token)
    result = _supabase_auth_request(f"{route}/verify", {
        "challenge_id": str(UUID(check["id"])), "code": code,
    }, access_token=token)
    access_token = result["access_token"]
    if not isinstance(access_token, str) or not access_token:
        raise ValueError("Missing access token")
    updated = {**account, "access_token": access_token}
    _verified_factors(updated)
    st.session_state["auth_user"] = updated
    st.session_state.pop(MFA_STATE, None)
    st.rerun()


def render_admin_mfa(account):
    st.info("變更模組權限前，請用驗證器完成第二因素驗證。")
    token = account["access_token"]
    scope = AccountScope.from_session(account)
    state = st.session_state.get(MFA_STATE)
    if not state or state["owner"] != scope:
        try:
            factors = _verified_factors(account)
        except (ValueError, RuntimeError, TypeError, KeyError):
            st.warning("暫時無法讀取這個帳號的驗證器。請稍後重試或重新登入。")
            return
        state = {"owner": scope, "factors": factors, "setup": None}
        st.session_state[MFA_STATE] = state
    if state["setup"]:
        factor, secret = state["setup"]
        st.text("把下方設定金鑰輸入你的驗證器 App，選擇依時間產碼。")
        st.code(secret, language=None)
        if st.button("取消設定驗證器"):
            try:
                _supabase_auth_request(f"factors/{factor}", access_token=token, method="DELETE")
            except (ValueError, RuntimeError):
                st.warning("暫時無法取消設定。請稍後重試。")
            else:
                st.session_state.pop(MFA_STATE, None)
                st.rerun()
            return
    elif state["factors"]:
        factor = st.selectbox("驗證器", tuple(state["factors"]), format_func=state["factors"].get)
    else:
        st.caption("第一次使用請先在手機的驗證器 App 新增正序帳號。")
        if st.button("設定驗證器"):
            try:
                created = _supabase_auth_request("factors", {"factor_type": "totp", "friendly_name": "正序"},
                                                 access_token=token)
                factor = str(UUID(created["id"]))
                secret = created["totp"]["secret"]
                if not isinstance(secret, str) or not re.fullmatch(r"[A-Z2-7]{16,128}", secret):
                    raise ValueError("Invalid authenticator secret")
            except (ValueError, RuntimeError, TypeError, KeyError):
                st.warning("暫時無法設定驗證器。請稍後重試。")
            else:
                state["setup"] = (factor, secret)
                st.rerun()
        return
    with st.form("platform_access_mfa_verify", clear_on_submit=True):
        code = st.text_input("驗證器六位數代碼", type="password", max_chars=6)
        submit = st.form_submit_button("驗證")
    if submit:
        if not re.fullmatch(r"[0-9]{6}", code):
            st.warning("請輸入驗證器顯示的六位數代碼。")
            return
        try:
            _verify(account, factor, code)
        except (ValueError, RuntimeError, KeyError, TypeError):
            st.warning("驗證未完成。請使用驗證器的新代碼再試。")
