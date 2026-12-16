"""Streamlit startup, navigation and authenticated routing."""

from hashlib import sha256
from pathlib import Path
import logging
import re
import streamlit as st

from .account_watchlist import init_account_watchlist
from .account_view import (
    render_account_gate,
)
from .accounts import (
    _confirm_recovery_email,
    _request_account_code,
)
from .administration import (
    _dual_grid_management_context,
    _render_dual_grid_management,
    _require_dual_grid_access,
)
from .dividend import reset_dividend_source_cache
from .foundation import AccountScope, failure_message, record_module_event, feature_enabled
from .grid_workspace import render_grid_workspace
from .background_view import can_manage_background, render_background
from .competition_view import render_competition
from .community_view import render_community
from .education_view import render_education
from .member_benefits_view import render_member_benefits
from .member_store_view import render_member_store
from .module_registry import (BACKGROUND, COMMUNITY, COMPETITION, DUAL_GRID_MODULE, EDUCATION,
                              GRID_GENERATOR, GRID_PAGE_KEY, GRID_PAGES, GRID_WORKSPACE, HEDGE, HISTORICAL_REPLAY,
                              MEMBER_BENEFITS, MEMBER_STORE, MODULE_GROUPS, PAPER_TRADING, TRADE_JOURNAL,
                              analysis_feature_statuses, group_display_name, module_display_name)
from .paper_view import render_paper
from .platform_access_view import ROUTES, read_access, render_platform_access, show_if_allowed
from .release_identity import source_fingerprint
from .panel import (
    render_analysis,
)
from .replay_view import render_replay
from .storage import (
    init_db,
)
from .trade_journal_view import render_trade_journal
from .workbench import (
    _close_workbench_on_module_change,
    _open_workbench_module,
    _render_hedge_workspace,
    _render_investment_workbench,
    _render_sidebar_stock_search,
)


_APP_ROOT = Path(__file__).resolve().parents[1]


def _read_release_fingerprint(root):
    try:
        return source_fingerprint(root)
    except OSError:
        return None


# Python modules and their imported callables can survive a Streamlit rerun.
# Do not use the digest of new files on disk as proof that they are executing.
_STARTUP_SOURCE = _read_release_fingerprint(_APP_ROOT)


def _render_platform_view(scope, target, render, *args):
    symbol = st.session_state.get("selected_stock_input", "")
    view_key = (scope, target, symbol)
    viewport = st.empty()
    if st.session_state.get("workbench_view_key") != view_key:
        # Replace the old view before a provider call can block. A distinct
        # container identity also prevents Streamlit from reusing the old DOM.
        viewport.info(f"正在載入：{module_display_name(target)}")
        st.session_state["workbench_view_key"] = view_key
    context_id = sha256(repr(view_key).encode()).hexdigest()[:20]
    with viewport.container(key=f"platform_view_{context_id}"):
        try:
            render(*args)
        except Exception as error:
            logging.getLogger(__name__).error("View failed: %s (%s)", target, type(error).__name__)
            record_module_event(st.session_state, scope, target, "暫時無法完成")
            st.error(failure_message(error, "目前無法開啟這個畫面。可從左側切換到其他模組。"))
        else:
            record_module_event(st.session_state, scope, target)


def run():
    st.set_page_config(page_title="正序｜投資研究與管理", layout="wide", page_icon="📈")
    root = _APP_ROOT
    if st.query_params.get("version") == "1":
        with st.sidebar.expander("應用程式版本", expanded=True):
            disk = _read_release_fingerprint(root)
            if disk is None or _STARTUP_SOURCE is None:
                st.warning("目前無法核對執行版本；請重啟隔離站後再驗收。")
                st.stop()
            st.caption("本程序啟動時的來源指紋（SHA-256）")
            st.code(_STARTUP_SOURCE, language=None, wrap_lines=True)
            if disk != _STARTUP_SOURCE:
                st.caption("目前磁碟來源指紋（不代表正在執行）")
                st.code(disk, language=None, wrap_lines=True)
                st.error("磁碟原始碼已更新，但本程序尚未重啟。請重啟後再驗收；本次不開放操作。")
                st.stop()
    reset_dividend_source_cache()
    theme_path = root / "assets" / "zhengxu.css"
    if theme_path.is_file():
        st.markdown(
            f'<style class="zhengxu-theme">{theme_path.read_text(encoding="utf-8")}</style>',
            unsafe_allow_html=True,
        )
    account_entry = (st.session_state.get("auth_user") or st.session_state.get("account_login_view")
                     or st.session_state.get("account_relogin_requested"))
    if account_entry:
        init_db()
    auth_user = render_account_gate()
    if not account_entry:
        init_db()
    try:
        scope = AccountScope.from_session(auth_user)
    except ValueError:
        st.error("登入狀態無法驗證。請登出後重新登入。")
        st.stop()
    init_account_watchlist(auth_user)
    navigation = st.sidebar.container()
    with st.sidebar.expander("設定／更新備援 Email"):
        with st.form("recovery_email_request_form"):
            recovery_email = st.text_input("備援 Email", key="recovery_email_input").strip().lower()
            request_email_code = st.form_submit_button("寄送信箱驗證碼", use_container_width=True)
        if request_email_code:
            if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", recovery_email):
                st.error("請輸入有效的 Email 地址。")
            else:
                try:
                    sent = _request_account_code(auth_user["id"], "bind_email", recovery_email)
                    if sent:
                        st.session_state["pending_recovery_email"] = recovery_email
                        st.success("驗證碼已寄出，請查看信箱。")
                    else:
                        st.warning("請稍候一分鐘後再重新寄送驗證碼。")
                except Exception:
                    st.error("目前無法寄送驗證信，請確認系統管理者已設定郵件服務。")
        if st.session_state.get("pending_recovery_email"):
            with st.form("recovery_email_verify_form"):
                email_code = st.text_input("六位數驗證碼", max_chars=6, key="recovery_email_code")
                confirm_email = st.form_submit_button("確認備援 Email", use_container_width=True)
            if confirm_email:
                if _confirm_recovery_email(auth_user["id"], email_code):
                    st.session_state.pop("pending_recovery_email", None)
                    st.success("備援 Email 已驗證並更新。")
                else:
                    st.error("驗證碼無效、已逾時或錯誤次數過多。")
    selected_stock = _render_sidebar_stock_search()

    st.sidebar.markdown("---")
    if feature_enabled("GVI_DUAL_GRID_ACCESS"):
        management = _dual_grid_management_context(auth_user)
        if st.session_state.get("module_access_open"):
            if navigation.button("返回策略模組", key="module_access_close"):
                st.session_state.pop("module_access_open", None)
                st.rerun()
            if management is None:
                st.warning("目前無法使用雙策略網格管理。")
            else:
                _render_dual_grid_management(auth_user, management)
            st.stop()
        if management and navigation.button("雙策略網格管理", key="module_access_open_button"):
            st.session_state["module_access_open"] = True
            st.rerun()

    access = read_access(auth_user)
    if feature_enabled("GVI_PLATFORM_MODULE_ACCESS"):
        can_manage = access and (access.get("global") is not None or access.get("delegated"))
        if can_manage and st.session_state.get("platform_access_open") == scope:
            if navigation.button("返回模組", key="platform_access_close"):
                st.session_state.pop("platform_access_open")
                st.rerun()
            _render_platform_view(scope, "模組權限管理", render_platform_access, auth_user, access)
            st.stop()
        if can_manage and navigation.button("模組權限管理", key="platform_access_open_button"):
            st.session_state["platform_access_open"] = scope
            st.rerun()

    navigation.markdown("### 選單")
    grid_workspace_enabled = feature_enabled("GVI_GRID_WORKSPACE")
    if grid_workspace_enabled:
        modules = {
            (GRID_WORKSPACE if module == GRID_GENERATOR else module):category
            for module,category in MODULE_GROUPS.items() if module not in GRID_PAGES[1:]
        }
        old_target = st.session_state.get("sidebar_strategy_selector")
        if old_target in GRID_PAGES:
            st.session_state[GRID_PAGE_KEY] = old_target
            st.session_state["sidebar_strategy_selector"] = GRID_WORKSPACE
    else:
        modules = dict(MODULE_GROUPS)
        if st.session_state.get("sidebar_strategy_selector") == GRID_WORKSPACE:
            old_page = st.session_state.get(GRID_PAGE_KEY)
            st.session_state["sidebar_strategy_selector"] = old_page if old_page in GRID_PAGES else GRID_GENERATOR
    replay_enabled = feature_enabled("GVI_HISTORICAL_REPLAY")
    paper_enabled = feature_enabled("GVI_PAPER_SIMULATION")
    competition_enabled = feature_enabled("GVI_SIMULATION_COMPETITION")
    benefits_enabled = feature_enabled("GVI_MEMBER_BENEFITS")
    store_enabled = feature_enabled("GVI_MEMBER_STORE")
    education_enabled = feature_enabled("GVI_EDUCATION")
    community_enabled = feature_enabled("GVI_COMMUNITY")
    hedge_enabled = feature_enabled("GVI_HEDGE_STUDY")
    journal_enabled = feature_enabled("GVI_TRADE_JOURNAL")
    background_enabled = feature_enabled("GVI_BACKGROUND_ADMIN") and can_manage_background(auth_user)
    if paper_enabled:
        modules[PAPER_TRADING] = "🎓 模擬與訓練"
    if replay_enabled:
        modules[HISTORICAL_REPLAY] = "🎓 模擬與訓練"
    if competition_enabled:
        modules[COMPETITION] = "🎓 模擬與訓練"
    if benefits_enabled:
        modules[MEMBER_BENEFITS] = "🎟️ 會員與活動"
    if store_enabled:
        modules[MEMBER_STORE] = "🎟️ 會員與活動"
    if education_enabled:
        modules[EDUCATION] = "🎓 模擬與訓練"
    if community_enabled:
        modules[COMMUNITY] = "💬 社群"
    if hedge_enabled:
        modules[HEDGE] = "🧰 策略研究"
    if journal_enabled:
        modules[TRADE_JOURNAL] = "🧭 投資組合"
    if background_enabled:
        modules[BACKGROUND] = "⚙️ 管理"
    elif st.session_state.get("sidebar_strategy_selector") == BACKGROUND:
        st.session_state.pop("sidebar_strategy_selector", None)
    workbench_open = st.session_state.get("workbench_open", not st.session_state.get("sidebar_strategy_selector"))
    if navigation.button("回模組" if workbench_open else "回首頁",
                         key="workbench_toggle", width="stretch"):
        st.session_state["workbench_open"] = not workbench_open
        if workbench_open and not st.session_state.get("sidebar_strategy_selector"):
            st.session_state["sidebar_strategy_selector"] = "📊 彩色 K 線圖與成交量"
        st.rerun()
    selected_module = navigation.selectbox(
        "選擇要檢視的分析面板：",
        options=list(modules),
        index=None,
        placeholder="選擇分析面板",
        format_func=lambda module: f"{group_display_name(modules[module])}｜{module_display_name(module)}",
        key="sidebar_strategy_selector",
        on_change=_close_workbench_on_module_change,
    )
    with navigation.container(key="workbench_navigation"):
        for group in dict.fromkeys(modules.values()):
            with st.expander(group_display_name(group), expanded=not workbench_open and modules.get(selected_module) == group):
                for index, (module, category) in enumerate(modules.items()):
                    if category == group:
                        st.button(module_display_name(module), key=f"workbench_menu_{index}", width="stretch",
                                  type="primary" if not workbench_open and module == selected_module else "secondary",
                                  on_click=_open_workbench_module, args=(module,))
        with st.expander("研究功能位置與狀態"):
            for name, status, hint in analysis_feature_statuses(feature_enabled("GVI_RADAR_FACTOR_STUDY")):
                st.markdown(f"**{name}｜{status}**")
                st.caption(hint)
    navigation.markdown("### 顯示設定")
    explanation_style = navigation.radio(
        "選擇顯示方式",
        options=["一般白話｜專業易讀", "生動童趣｜生活比喻"],
        key="explanation_style_selector",
        help="切換說明用詞、提示卡片和 AI 報告風格；不會改動行情資料、指標公式或策略門檻。",
    )
    navigation.caption("童趣版用比喻幫助理解，仍保留虧損風險、資料限制與非買賣指令提醒。")
    if workbench_open:
        _render_platform_view(scope, "投資工作台", _render_investment_workbench, auth_user, explanation_style)
        st.stop()
    if selected_module == DUAL_GRID_MODULE:
        _require_dual_grid_access(auth_user)
    if selected_module in ROUTES and not show_if_allowed(access, ROUTES[selected_module]):
        record_module_event(st.session_state, scope, selected_module, "未開放")
        st.stop()
    if replay_enabled and selected_module == HISTORICAL_REPLAY:
        _render_platform_view(scope, selected_module, render_replay, scope, auth_user)
    elif paper_enabled and selected_module == PAPER_TRADING:
        _render_platform_view(scope, selected_module, render_paper, auth_user)
    elif competition_enabled and selected_module == COMPETITION:
        _render_platform_view(scope, selected_module, render_competition, auth_user)
    elif benefits_enabled and selected_module == MEMBER_BENEFITS:
        _render_platform_view(scope, selected_module, render_member_benefits, auth_user)
    elif store_enabled and selected_module == MEMBER_STORE:
        _render_platform_view(scope, selected_module, render_member_store, auth_user)
    elif education_enabled and selected_module == EDUCATION:
        _render_platform_view(scope, selected_module, render_education, auth_user)
    elif community_enabled and selected_module == COMMUNITY:
        _render_platform_view(scope, selected_module, render_community, auth_user)
    elif background_enabled and selected_module == BACKGROUND:
        _render_platform_view(scope, selected_module, render_background, auth_user)
    elif hedge_enabled and selected_module == HEDGE:
        _render_platform_view(scope, selected_module, _render_hedge_workspace, auth_user)
    elif journal_enabled and selected_module == TRADE_JOURNAL:
        _render_platform_view(scope, selected_module, render_trade_journal, auth_user)
    elif grid_workspace_enabled and selected_module == GRID_WORKSPACE:
        _render_platform_view(scope, selected_module, render_grid_workspace, auth_user, selected_stock, explanation_style)
    elif selected_module in MODULE_GROUPS:
        _render_platform_view(scope, selected_module, render_analysis,
                              auth_user, selected_stock, selected_module, explanation_style)
