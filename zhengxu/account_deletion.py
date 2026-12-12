"""Accept or withdraw an account owner's request for a later deletion review."""

from uuid import UUID, uuid4

import streamlit as st

from .account_paged_export import read_export_time
from .accounts import _supabase_auth_request, read_own_auth_profile
from .foundation import AccountScope, ServiceReadError, failure_message
from .simulation_api import request_simulation_rpc


def _deletion_action(account, procedure, payload):
    scope = AccountScope.from_session(account)
    data = request_simulation_rpc(account, procedure, payload)
    if not isinstance(data, dict) or data.get("account_id") != str(scope.cloud_id) or "request" not in data:
        raise ServiceReadError()
    row = data["request"]
    if row is None and procedure == "gvi_account_deletion_status":
        return None
    if not isinstance(row, dict) or row.get("state") not in ("pending", "withdrawn"):
        raise ServiceReadError()
    try:
        identifier = str(UUID(row.get("id")))
    except (ValueError, TypeError, AttributeError) as error:
        raise ServiceReadError() from error
    submitted_at = read_export_time(row.get("requested_at"))
    withdrawn_at = row.get("withdrawn_at")
    if (row["state"] == "withdrawn") != (withdrawn_at is not None):
        raise ServiceReadError()
    if withdrawn_at is not None and read_export_time(withdrawn_at) < submitted_at:
        raise ServiceReadError()
    return {**row, "id": identifier}


def submit_account_deletion_request(account, password, request_id):
    scope = AccountScope.from_session(account)
    if not isinstance(password, str) or not password:
        raise ValueError("請確認密碼。")
    profile = read_own_auth_profile(account)
    email = profile.get("email")
    if not isinstance(email, str) or not email:
        raise ServiceReadError(401)
    login = _supabase_auth_request("token?grant_type=password", {"email": email, "password": password})
    user = login.get("user") if isinstance(login, dict) else None
    token = login.get("access_token") if isinstance(login, dict) else None
    if (not isinstance(user, dict) or user.get("id") != str(scope.cloud_id)
            or user.get("is_anonymous") is not False or not isinstance(token, str) or not token):
        raise ServiceReadError(401)
    try:
        return _deletion_action({**account, "access_token": token}, "gvi_request_account_deletion",
                                {"p_request": str(request_id), "p_confirmed": True})
    finally:
        try:
            _supabase_auth_request("logout?scope=local", {}, access_token=token)
        except (ValueError, RuntimeError, OSError):
            # The short-lived proof is not retained. A cleanup error must not
            # mask the already persisted request or a request failure.
            pass


def render_account_deletion_request(account):
    scope = AccountScope.from_session(account)
    if scope.cloud_id is None:
        return
    key = f"account_deletion_{scope.cloud_id}"
    with st.sidebar.expander("帳號刪除申請"):
        if st.session_state.pop(f"{key}_saved", None):
            st.success("申請狀態已更新。")
        try:
            request = _deletion_action(account, "gvi_account_deletion_status", {})
        except (ServiceReadError, ValueError, RuntimeError) as error:
            st.warning(failure_message(error, "目前無法核對刪除申請。"))
            return
        if request is not None and request["state"] == "pending":
            st.info("刪除申請待處理。你仍可登入並匯出資料。")
            st.caption(f"申請編號 {request['id']}")
            if st.button("撤回這筆申請", key=f"{key}_withdraw"):
                try:
                    withdrawn = _deletion_action(account, "gvi_withdraw_account_deletion", {"p_request": request["id"]})
                    if withdrawn["id"] != request["id"] or withdrawn["state"] != "withdrawn":
                        raise ServiceReadError()
                except (ServiceReadError, ValueError, RuntimeError) as error:
                    st.warning(failure_message(error, "目前無法撤回申請。重新整理後可核對狀態。"))
                else:
                    st.session_state[f"{key}_saved"] = True
                    st.rerun()
            return

        if request is not None:
            st.caption("上一筆申請已撤回。")
        st.caption("建議先下載需保存的資料。申請送出後會等待資料保留範圍確認。")
        with st.form(f"{key}_form", clear_on_submit=True):
            confirmation = st.text_input("輸入「申請刪除」", key=f"{key}_confirmation")
            password = st.text_input("重新輸入登入密碼", type="password", key=f"{key}_password")
            submit = st.form_submit_button("送出刪除申請")
        if submit:
            if confirmation.strip() != "申請刪除":
                st.warning("請輸入完整確認文字。")
                return
            try:
                row = submit_account_deletion_request(account, password, uuid4())
                if row["state"] != "pending":
                    raise ServiceReadError()
            except (ServiceReadError, ValueError, RuntimeError) as error:
                st.warning(failure_message(error, "無法確認這次申請。請核對登入密碼並重新整理狀態。"))
            else:
                st.session_state[f"{key}_saved"] = True
                st.rerun()
