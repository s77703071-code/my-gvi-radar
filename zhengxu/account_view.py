"""Public welcome, sign-in and account recovery forms."""

from dataclasses import dataclass
from math import isfinite
import os
import re
from typing import Callable
from urllib.parse import urlsplit
import time
import streamlit as st

from .account_export import render_account_portfolio_export
from .account_research_export import render_account_research_export, research_export_sections
from .account_membership_export import render_account_membership_export
from .account_trade_export import render_account_trade_export, trade_export_sections
from .account_community_export import community_export_sections, render_account_community_export
from .account_deletion import render_account_deletion_request
from .accounts import (
    _complete_supabase_password_reset,
    _register_account,
    _refresh_account_session,
    _request_supabase_password_reset,
    _verify_account,
    update_own_display_name,
)
from .foundation import AccountScope, Failure, ServiceReadError, feature_enabled
from .simulation_api import request_simulation_rpc
from .research_workflow_view import render_research_workflow
from .workbench import (
    _logout_account,
)


def _render_account_exports(account):
    exporters = (
        ("GVI_ACCOUNT_PORTFOLIO_EXPORT", "帳號與投資帳本", render_account_portfolio_export, None),
        ("GVI_ACCOUNT_RESEARCH_EXPORT", "研究及歷史重播", render_account_research_export, research_export_sections),
        ("GVI_ACCOUNT_MEMBERSHIP_EXPORT", "會員及學習", render_account_membership_export, None),
        ("GVI_ACCOUNT_TRADE_EXPORT", "模擬、競賽與成交筆記", render_account_trade_export, trade_export_sections),
        ("GVI_ACCOUNT_COMMUNITY_EXPORT", "社群及通知", render_account_community_export, community_export_sections),
    )
    available = {}
    for flag, label, render, get_sections in exporters:
        if feature_enabled(flag):
            sections = get_sections() if get_sections is not None else None
            if sections is None or sections:
                available[label] = (render, sections)
    if not available or AccountScope.from_session(account).cloud_id is None:
        return
    with st.sidebar.expander("個人資料匯出"):
        selected = (st.selectbox("匯出類別", tuple(available), key="account_profile_export_category")
                    if len(available) > 1 else next(iter(available)))
        render, sections = available[selected]
        if sections is None:
            render(account)
        else:
            render(account, sections)


def _render_account_profile(account):
    scope = AccountScope.from_session(account)
    if scope.cloud_id is None:
        return
    with st.sidebar.expander("個人資料"):
        st.text(f"登入 Email {account['email']}")
        with st.form(f"account_profile_{scope.local_id}"):
            name = st.text_input("顯示名稱", value=account.get("display_name") or account["username"],
                                 max_chars=32, key=f"account_profile_name_{scope.local_id}")
            save = st.form_submit_button("儲存顯示名稱")
        if st.session_state.pop("account_profile_saved", None) == scope:
            st.success("顯示名稱已更新。")
        if save:
            try:
                value = update_own_display_name(account, name)
            except ValueError as error:
                # Auth rejection may also be a ValueError. Only show local validation messages.
                text = str(error)
                st.warning(text if text.startswith(("顯示名稱", "請輸入顯示名稱")) else "登入狀態無法核對，請重新登入。")
            except Exception:
                st.error("暫時無法更新顯示名稱，請稍後重試。")
            else:
                st.session_state["auth_user"] = {**account, "display_name": value}
                st.session_state["account_profile_saved"] = scope
                st.rerun()


def _public_information_url(setting):
    try:
        value = os.environ.get(setting) or st.secrets.get(setting, "")
    except Exception:
        value = os.environ.get(setting, "")
    try:
        url = urlsplit(str(value).strip())
        if (url.scheme == "https" and url.hostname and not url.username and not url.password
                and not any(ch.isspace() for ch in url.geturl())):
            return url.geturl()
    except ValueError:
        pass
    return ""


def _render_public_information():
    st.caption("正序專案維護。本平台協助查核行情、測試策略與整理投資組合，不提供下單或報酬保證。")
    with st.expander("關於正序、資料與投資風險"):
        st.write(
            "先核對行情來源與日期，再用回測或模擬比較策略；最後可回到投資組合查看資金與風險。"
            "示範採固定資料，不需登入。回測不代表未來績效；行情商或模型可能延遲、缺漏或出錯，請自行查證。"
        )
        st.write(
            "登入與驗證由 Supabase Auth 提供。平台使用帳號識別登入者，"
            "投資帳本與其他個人資料功能依帳號及目前啟用的權限分開。"
        )
        for label, key in (
            ("隱私政策", "GVI_PUBLIC_PRIVACY_URL"),
            ("使用條款", "GVI_PUBLIC_TERMS_URL"),
            ("聯絡維護者", "GVI_PUBLIC_CONTACT_URL"),
        ):
            url = _public_information_url(key)
            if url:
                st.link_button(label, url)
            else:
                st.caption(f"{label}連結尚未公開。")


@dataclass(frozen=True)
class ManagedBrowserSession:
    """Server-only dependency, never constructed from browser claims.

    Resolve must verify the current opaque session and return one account with an
    unexpired Supabase access token, or None. Revoke returns True only on confirmed
    invalidation. The normal application entry point never creates this dependency.
    """
    resolve: Callable[[], dict | None]
    revoke: Callable[[], bool]


def _managed_scope(account):
    scope = AccountScope.from_session(account)
    access = account.get("access_token")
    expires = account.get("access_expires_at")
    display = account.get("display_name") or account.get("username")
    if (scope.cloud_id is None or not isinstance(access, str) or not access.strip()
            or not isinstance(display, str) or not display.strip()
            or type(expires) not in (int, float) or not isfinite(expires) or expires <= time.time()):
        raise ValueError("Missing or expired managed account")
    return scope


def _render_managed_account(session):
    """Recheck on every render; never fall back to a cached or password-form account."""
    logout_pending = "managed_browser_logout_pending"
    logout_clicked = st.sidebar.button(
        "重試登出" if st.session_state.get(logout_pending) else "登出", key="managed_browser_logout",
    )
    if logout_clicked:
        _logout_account()
        st.session_state[logout_pending] = True
        try:
            if session.revoke() is not True:
                raise ServiceReadError()
        except ServiceReadError:
            st.warning("未能確認伺服器端登出，已關閉本頁私人內容。請重試登出。")
        else:
            st.session_state.pop(logout_pending, None)
            st.info("已登出。")
        st.stop()
    if st.session_state.get(logout_pending):
        st.warning("尚未確認伺服器端登出。請按重試登出。")
        st.stop()

    try:
        account = session.resolve()
        scope = _managed_scope(account) if account is not None else None
    except (ValueError, ServiceReadError):
        _logout_account()
        st.warning("無法核對工作階段，未載入私人資料。")
        st.button("重新核對工作階段", key="managed_browser_retry")
        st.stop()
    if scope is None:
        _logout_account()
        st.info("尚未登入或工作階段已失效。請從原登入入口重新登入。")
        st.stop()

    previous = st.session_state.get("auth_user")
    if previous is not None:
        try:
            prior_scope = AccountScope.from_session(previous)
        except ValueError:
            prior_scope = None
        if prior_scope != scope:
            _logout_account()
    st.session_state["auth_user"] = account
    st.sidebar.success(f"已登入：{account.get('display_name') or account['username']}")
    return account


def render_account_gate(*, managed_session=None):
    st.sidebar.markdown("### 正序")
    if managed_session is not None:
        return _render_managed_account(managed_session)
    if st.session_state.pop("account_relogin_requested", False):
        _logout_account()
        st.session_state["account_login_view"] = True
    auth_user = st.session_state.get("auth_user")
    if auth_user and feature_enabled("GVI_AUTH_SESSION_REFRESH"):
        refreshed = _refresh_account_session(auth_user)
        if refreshed is not None and refreshed is not auth_user:
            st.session_state["auth_user"] = refreshed
    else:
        refreshed = auth_user
    auth_user = refreshed
    expires_at = auth_user.get("access_expires_at") if auth_user else None
    if (auth_user is None and st.session_state.get("auth_user")) or (
        expires_at is not None and expires_at <= time.time()
    ):
        _logout_account()
        st.session_state["account_login_view"] = True
        auth_user = None
        st.warning("登入已過期，請重新登入。")
    if auth_user and feature_enabled("GVI_ACCOUNT_SESSION_GUARD"):
        try:
            if request_simulation_rpc(auth_user, "gvi_account_session_check", {}) is not True:
                raise ServiceReadError()
        except ServiceReadError as error:
            if error.reason in (Failure.AUTH, Failure.FORBIDDEN):
                _logout_account()
                st.session_state["account_login_view"] = True
                auth_user = None
                st.warning("登入已失效或帳號目前無法使用。請重新登入。")
            else:
                st.sidebar.button("登出", key="account_logout", on_click=_logout_account)
                st.warning("目前無法核對登入狀態，已暫停顯示帳號資料。可在站內重試，不需重新整理瀏覽器。")
                # A widget rerun rechecks the server guard on the same connection.
                st.button("重新核對登入狀態", key="account_session_guard_retry")
                st.stop()

    if auth_user:
        st.sidebar.success(f"已登入：{auth_user.get('display_name') or auth_user['username']}")
        st.sidebar.button("登出", key="account_logout", on_click=_logout_account)
        st.sidebar.caption("目前重新整理網頁會要求再登入。已確認儲存到雲端的資料不受影響；未儲存草稿可能不保留。")
        if feature_enabled("GVI_ACCOUNT_PROFILE"):
            _render_account_profile(auth_user)
        _render_account_exports(auth_user)
        if feature_enabled("GVI_ACCOUNT_DELETION_REQUEST"):
            render_account_deletion_request(auth_user)
    else:
        st.sidebar.caption("登入後可使用投資工作台，投資組合資料依帳號分開保存。")
        if st.session_state.get("account_public_demo", False):
            if st.button("返回正序首頁", key="close_public_demo"):
                st.session_state.pop("account_public_demo", None)
                st.rerun()
            st.caption("這是免登入的固定資料示範，不會讀取投資帳本。")
            render_research_workflow({"id": 1}, None, demo_only=True)
            st.stop()
        if not st.session_state.get("account_login_view", False):
            st.markdown("""
                <section class="zhengxu-login-hero">
                  <h1>正序投資研究與管理</h1>
                  <p>查核行情、比較策略、管理投資組合。用可追溯的資料做自己的投資研究。</p>
                </section>
            """, unsafe_allow_html=True)
            splash_cols = st.columns([1, 1.3, 1])
            with splash_cols[1]:
                if st.button("🔐 登入或建立帳號", type="primary", use_container_width=True, key="open_account_login"):
                    st.session_state["account_login_view"] = True
                    st.rerun()
                if st.button("看免登入示範", width="stretch", key="open_public_demo"):
                    st.session_state["account_public_demo"] = True
                    st.rerun()
            _render_public_information()
            st.stop()

        st.markdown("""
            <div style="max-width:820px;margin:1.5rem auto 1rem;text-align:center;">
              <div style="color:#60a5fa;font-size:.75rem;font-weight:800;letter-spacing:.14em;">INVESTMENT RESEARCH WORKSPACE</div>
              <h2 style="margin:.35rem 0 .25rem;">登入正序投資工作台</h2>
              <p style="color:#94a3b8;margin:0;">投資組合資料僅會顯示在登入帳號中。</p>
            </div>
        """, unsafe_allow_html=True)
        auth_columns = st.columns([1, 1.5, 1])
        with auth_columns[1]:
            login_tab, register_tab, reset_tab = st.tabs(["登入", "建立帳號", "忘記密碼"])
            with login_tab:
                with st.form("account_login_form_main"):
                    login_name = st.text_input("註冊 Email", key="login_username_main").strip().lower()
                    login_password = st.text_input("密碼", type="password", key="login_password_main")
                    login_submit = st.form_submit_button("登入", use_container_width=True)
                if login_submit:
                    account = _verify_account(login_name, login_password)
                    if account:
                        if not feature_enabled("GVI_AUTH_SESSION_REFRESH"):
                            account.pop("refresh_token", None)
                        st.session_state["auth_user"] = account
                        st.session_state.pop("account_login_view", None)
                        st.rerun()
                    st.error("登入失敗。請確認 Email、密碼，或先完成 Supabase 寄出的信箱驗證。")
            with register_tab:
                st.caption("帳號驗證由 Supabase Auth 管理；登入時請使用註冊 Email。")
                with st.form("account_register_form_main"):
                    register_name = st.text_input("顯示帳號（3–32 位英數或底線）", key="register_username_main").strip()
                    register_email = st.text_input("Email（登入與密碼重設使用）", key="register_email_main").strip().lower()
                    register_password = st.text_input("建立密碼（至少 8 位）", type="password", key="register_password_main")
                    register_confirm = st.text_input("再次輸入密碼", type="password", key="register_password_confirm_main")
                    register_submit = st.form_submit_button("建立帳號", use_container_width=True)
                if register_submit:
                    if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", register_name):
                        st.error("顯示帳號需為 3–32 位英數字或底線。")
                    elif not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", register_email):
                        st.error("請輸入有效的 Email。")
                    elif len(register_password) < 8:
                        st.error("密碼至少需要 8 位。")
                    elif register_password != register_confirm:
                        st.error("兩次輸入的密碼不一致。")
                    else:
                        try:
                            user_id = _register_account(register_name, register_password, register_email)
                            if user_id is None:
                                st.success("註冊申請已送出。請先查看 Email 並完成 Supabase 信箱驗證，再使用 Email 與密碼登入。")
                            else:
                                st.session_state["auth_user"] = {
                                    "id": user_id, "username": register_name, "email": register_email
                                }
                                st.session_state.pop("account_login_view", None)
                                st.rerun()
                        except Exception:
                            st.error("註冊未完成。請核對資料或稍後重試。")
            with reset_tab:
                st.caption("Supabase 將寄送一次性驗證碼；請在信件範本中使用 {{ .Token }}，再於此輸入驗證碼。")
                with st.form("password_reset_request_form_main"):
                    reset_email = st.text_input("註冊 Email", key="reset_request_email_main").strip().lower()
                    request_reset = st.form_submit_button("寄送密碼重設驗證碼", use_container_width=True)
                if request_reset:
                    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", reset_email):
                        st.error("請輸入有效的 Email。")
                    else:
                        try:
                            _request_supabase_password_reset(reset_email)
                            st.session_state["supabase_reset_email"] = reset_email
                            st.success("若此 Email 已註冊，Supabase 將寄送驗證碼。請查看收件匣及垃圾郵件匣。")
                        except Exception:
                            st.error("目前無法寄送重設信。請稍後再試。")
                pending_reset_email = st.session_state.get("supabase_reset_email", "")
                if pending_reset_email:
                    with st.form("password_reset_complete_form_main"):
                        st.caption(f"重設帳號：{pending_reset_email}")
                        reset_token = st.text_input("Email 中的驗證碼", max_chars=12, key="supabase_reset_token_main").strip()
                        reset_new_password = st.text_input("新密碼（至少 8 位）", type="password", key="supabase_reset_new_password_main")
                        reset_confirm = st.text_input("再次輸入新密碼", type="password", key="supabase_reset_confirm_password_main")
                        complete_reset = st.form_submit_button("確認重設密碼", use_container_width=True)
                    if complete_reset:
                        if len(reset_new_password) < 8:
                            st.error("新密碼至少需要 8 位。")
                        elif reset_new_password != reset_confirm:
                            st.error("兩次輸入的新密碼不一致。")
                        elif not reset_token:
                            st.error("請輸入 Email 中的驗證碼。")
                        else:
                            try:
                                _complete_supabase_password_reset(
                                    pending_reset_email, reset_token, reset_new_password
                                )
                                st.session_state.pop("supabase_reset_email", None)
                                st.success("密碼已重設，請使用新密碼登入。")
                            except Exception:
                                st.error("密碼重設失敗。請核對驗證碼或重新申請。")
        back_cols = st.columns([1, 1.5, 1])
        with back_cols[1]:
            if st.button("返回首頁", key="account_login_back", use_container_width=True):
                st.session_state["account_login_view"] = False
                st.rerun()
        st.stop()
    return auth_user
