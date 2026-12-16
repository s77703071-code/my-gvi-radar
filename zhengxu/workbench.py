"""Investment workbench, navigation callbacks and session cleanup."""

from base64 import b64encode
from contextlib import closing
from pathlib import Path
from plotly.subplots import make_subplots
import os

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import re
import requests
import sqlite3
import streamlit as st
from unicodedata import normalize

from .account_watchlist import watchlist_description
from .asset_state import build_asset_state
from .chart_view import daily_candlestick, render_chart_workspace
from .foundation import ACTIVITY_KEY, AccountScope, ServiceReadError, failure_message, module_events, feature_enabled
from .hedge_view import render_hedge
from .module_registry import DUAL_GRID_MODULE, EDUCATION, FIXED_GRID_PLAN_KEY, GRID_COMPARE, GRID_PAGE_KEY, GRID_PAGES, GRID_WORKSPACE, RADAR, module_display_name
from .notifications_view import render_notifications
from .market_data import (
    INDEX_HISTORY_PERIOD,
    STOCK_NAME_MAP,
    WORKBENCH_INDEXES,
    _market_index_history,
    _render_market_overview,
    get_trader_watchlist_symbols,
    market_index_caption,
)
from .taiwan_index import TAIEX_SOURCE
from .portfolio import (
    PILOT_INCOME_CORRECTION_STATE,
    PILOT_INCOME_STATE,
    PILOT_POSITION_DELETE_STATE,
    PILOT_POSITION_EDIT_STATE,
    PILOT_POSITION_STATE,
    PILOT_SETTINGS_STATE,
    PILOT_SNAPSHOT_STATE,
    PILOT_TRADE_CORRECTION_STATE,
    PILOT_TRADE_STATE,
    _is_portfolio_pilot,
    _pilot_trade_display,
    _read_pilot_trade_entries,
    _read_portfolio_pilot,
)
from .portfolio_research import format_twd, render_cash_valuation, valuation_total_label
from .research_handoff import RESEARCH_WORKFLOW_TAB, WORKBENCH_TAB_KEY
from .research_workflow_view import render_research_workflow
from .simulation_api import request_simulation_rpc
from .storage import (
    DB_FILE,
    _read_legacy_positions,
)


def _logout_account():
    st.session_state.pop(ACTIVITY_KEY, None)
    st.session_state.pop(FIXED_GRID_PLAN_KEY, None)
    st.session_state.pop(PILOT_SETTINGS_STATE, None)
    st.session_state.pop(PILOT_POSITION_STATE, None)
    st.session_state.pop(PILOT_POSITION_EDIT_STATE, None)
    st.session_state.pop(PILOT_POSITION_DELETE_STATE, None)
    st.session_state.pop(PILOT_SNAPSHOT_STATE, None)
    st.session_state.pop(PILOT_INCOME_STATE, None)
    st.session_state.pop(PILOT_TRADE_STATE, None)
    st.session_state.pop(PILOT_TRADE_CORRECTION_STATE, None)
    st.session_state.pop("trade_correction_selection", None)
    st.session_state.pop(PILOT_INCOME_CORRECTION_STATE, None)
    st.session_state.pop("income_correction_selection", None)
    for key in list(st.session_state.keys()):
        if key in (
            "auth_user", "pending_recovery_email", "gemini_api_key_input",
            "openai_api_key_input", "openai_model_input", "sidebar_strategy_selector", "selected_stock_input",
            "trader_backtest_history", "explanation_style_selector", "inst_strategy_flow_streak",
            "institutional_top10_view",
        ) or key.startswith((
            "port_", "portfolio_", "grid_", "dual_grid_", "module_access_", "platform_access_", "login_", "register_", "recovery_",
            "password_reset_", "reset_", "supabase_reset_", "finmind_user_token_",
            "inst_top10_", "inst_card_", "inst_streak_", "inst_quote_",
            "finmind_token_ack_", "finmind_shared_ack_", "branch_data_source_", "broker_branch_ai_",
            "chip_branch_csv_last_",
            "account_ai_report:", "account_ai_report_draft:", "account_ai_report_retry:",
            "account_profile_", "account_research_export_", "account_membership_export_",
            "account_trade_export_", "account_community_export_", "account_deletion_",
            "ai_report_", "ai_provider_", "send_ai_report_email_",
            "stock_screen_", "research_note_", "satellite_grid:",
            "workbench_", "stock_search_", "trader_watchlist_", "trader_watch_ticker_", "observer_action_notice_",
        )):
            st.session_state.pop(key, None)


def _clear_finmind_session_token(token_key, acknowledgement_key):
    """Remove a user-entered provider token and its acknowledgement from this session."""
    st.session_state.pop(token_key, None)
    st.session_state.pop(acknowledgement_key, None)


def _close_workbench_on_module_change():
    st.session_state.pop("workbench_open", None)
    st.session_state.pop("workbench_watch_symbol", None)


def _open_workbench_module(module):
    _close_workbench_on_module_change()
    if module in GRID_PAGES and feature_enabled("GVI_GRID_WORKSPACE"):
        st.session_state[GRID_PAGE_KEY] = module
        module = GRID_WORKSPACE
    st.session_state["sidebar_strategy_selector"] = module


DEFAULT_RESEARCH_SYMBOL = "3293.TWO"
STOCK_SEARCH_PATTERN = re.compile(r"\^?[A-Z0-9][A-Z0-9.=^\-]{0,23}")


def _stock_search_lookup(ticker):
    """Resolve exact local catalog names and codes, never infer a market from missing quotes."""
    symbol = normalize("NFKC", str(ticker or "")).strip().upper()
    if not STOCK_SEARCH_PATTERN.fullmatch(symbol):
        matches = [code for code, name in STOCK_NAME_MAP.items() if normalize("NFKC", name).upper() == symbol]
        if len(matches) == 1:
            return matches[0], None
        if matches:
            return None, f"公司名稱符合多個標的：{'、'.join(matches)}。請輸入代碼；目前標的未更改。"
        return None, "找不到相符的內建公司名稱或有效代碼。請輸入完整代碼，例如 2330.TW 或 NVDA；目前標的未更改。"
    explicit = re.fullmatch(r"([0-9]{4})[.](TW|TWO)", symbol)
    if explicit and symbol not in STOCK_NAME_MAP:
        alternative = f"{explicit.group(1)}." + ("TWO" if explicit.group(2) == "TW" else "TW")
        if alternative in STOCK_NAME_MAP:
            return None, f"{STOCK_NAME_MAP[alternative]}的內建代碼為 {alternative}，請改用該代碼；目前標的未更改。"
    if re.fullmatch(r"[0-9]{4}", symbol):
        taiwan_symbols = [symbol + suffix for suffix in (".TW", ".TWO") if symbol + suffix in STOCK_NAME_MAP]
        if len(taiwan_symbols) != 1:
            return None, (
                f"無法從內建清單唯一確認 {symbol} 的市場。"
                f"請加上 .TW（上市）或 .TWO（上櫃）；目前標的未更改。"
            )
        symbol = taiwan_symbols[0]
    return symbol, None


def _jump_to_stock_diagnosis(ticker, *, error_key="stock_search_error"):
    symbol, error = _stock_search_lookup(ticker)
    if error:
        st.session_state[error_key] = error
        return
    _open_workbench_module("📊 彩色 K 線圖與成交量")
    st.session_state["selected_stock_input"] = symbol
    st.session_state["stock_search_query"] = symbol
    st.session_state.pop("stock_search_error", None)
    st.session_state.pop("workbench_search_error", None)


def _submit_sidebar_stock_search():
    _jump_to_stock_diagnosis(st.session_state.get("stock_search_query"))



def _render_sidebar_stock_search():
    active = st.session_state.setdefault("selected_stock_input", DEFAULT_RESEARCH_SYMBOL)
    if "stock_search_query" not in st.session_state:
        st.session_state["stock_search_query"] = active
    st.sidebar.markdown("---")
    st.sidebar.markdown("### 🔍 全球個股即時診斷")
    st.sidebar.caption("內建清單可輸入完整公司名稱或台股四位代碼；其他台股請加 `.TW`（上市）或 `.TWO`（上櫃）。按 Enter 或按鈕開啟 K 線。")
    with st.sidebar.form("stock_search", border=False, enter_to_submit=True):
        st.text_input("輸入股票代碼或公司名稱：", key="stock_search_query")
        st.form_submit_button("開啟個股 K 線", on_click=_submit_sidebar_stock_search, width="stretch")
    if error := st.session_state.get("stock_search_error"):
        st.sidebar.warning(error)
    return active


def _open_workbench_watch_symbol():
    ticker = st.session_state.get("workbench_watch_symbol")
    if ticker:
        _jump_to_stock_diagnosis(ticker)


def _render_workbench_watchlist():
    st.subheader("自選股")
    st.caption(watchlist_description())
    symbols = get_trader_watchlist_symbols()
    if symbols:
        st.selectbox(
            "選擇代碼以開啟個股診斷", symbols, index=None, placeholder="選擇自選股",
            key="workbench_watch_symbol", on_change=_open_workbench_watch_symbol,
        )
    else:
        st.info("目前沒有自選股，可到三雷達新增觀察代碼。")
    st.button("到三雷達編輯自選股", key="workbench_edit_watchlist",
              on_click=_open_workbench_module, args=(RADAR,))


def _submit_workbench_search():
    _jump_to_stock_diagnosis(st.session_state.get("workbench_search_input"), error_key="workbench_search_error")


def _render_workbench_header(histories=None):
    with st.container(key="workbench_topbar"):
        search, quotes = st.columns([1, 3], vertical_alignment="center")
        with search:
            with st.form("workbench_search", border=False):
                st.text_input("搜尋股票代碼或名稱", placeholder="代碼／名稱",
                              key="workbench_search_input", label_visibility="collapsed")
                st.form_submit_button("搜尋", on_click=_submit_workbench_search, width="stretch")
            if error := st.session_state.get("workbench_search_error"):
                st.warning(error)
        with quotes.container(key="workbench_market_cards"):
            _render_market_overview(compact=True, histories=histories)


def _render_workbench_market_trend(account, histories=None):
    st.subheader("大盤走勢分析")
    symbols = {name: ticker for name, ticker, _ in WORKBENCH_INDEXES}
    label = st.radio("選擇市場指數", list(symbols), horizontal=True, key="workbench_index",
                     label_visibility="collapsed")
    symbol = symbols[label]
    history = (_market_index_history(symbol, INDEX_HISTORY_PERIOD) if histories is None
               else histories.get(symbol))
    if history is None:
        st.info("大盤走勢資料暫缺。")
        return
    closes = pd.to_numeric(history["Close"], errors="coerce").sort_index()
    closes = closes[closes.index.notna() & np.isfinite(closes) & (closes > 0)]
    if closes.empty:
        st.info("大盤走勢資料暫缺。")
        return

    ohlc = ("Open", "High", "Low", "Close")
    volume = pd.to_numeric(history["Volume"], errors="coerce") if "Volume" in history else None
    if volume is not None:
        volume = volume[volume.index.notna() & np.isfinite(volume) & (volume >= 0)].sort_index()
    has_volume = volume is not None and not volume.empty and (volume > 0).any()
    plot = (make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=.04, row_heights=[.78, .22])
            if has_volume else go.Figure())
    if set(ohlc).issubset(history.columns):
        candles = history.loc[:, list(ohlc)].apply(pd.to_numeric, errors="coerce").sort_index()
        candles = candles[candles.index.notna() & (np.isfinite(candles) & (candles > 0)).all(axis=1)]
        candles = candles[(candles["High"] >= candles[["Open", "Close", "Low"]].max(axis=1))
                          & (candles["Low"] <= candles[["Open", "Close"]].min(axis=1))]
        if not candles.empty:
            plot.add_trace(daily_candlestick(candles,label))
    if not plot.data:
        plot.add_trace(go.Scatter(x=closes.index, y=closes, name=label, mode="lines+markers",
                                  line={"color": "#177957", "width": 2}))
    for period, color in ((5, "#d99431"), (10, "#5879bf")):
        if len(closes) >= period:
            plot.add_trace(go.Scatter(x=closes.index, y=closes.rolling(period).mean(), mode="lines",
                                      name=f"MA{period}", line={"color": color, "width": 1.2}))
    if has_volume:
        plot.add_trace(go.Bar(x=volume.index, y=volume, name="成交量", marker_color="#82b8a2",
                              showlegend=False), row=2, col=1)
    span = [(closes.index[0].date() - pd.Timedelta(days=1)).isoformat(),
            (closes.index[-1].date() + pd.Timedelta(days=1)).isoformat()]
    plot.update_xaxes(type="date", range=span, rangeslider_visible=False,
                      hoverformat="%Y-%m-%d", spikemode="across", spikesnap="cursor")
    plot.update_yaxes(side="right", spikemode="across", spikesnap="cursor")
    plot.update_layout(height=465, margin=dict(l=8, r=12, t=35, b=36), template="plotly_white",
                       showlegend=len(closes) >= 5, legend=dict(orientation="h", y=1.13),
                       dragmode="pan", newshape=dict(line=dict(color="#d04d38", width=2)))
    source = TAIEX_SOURCE if symbol == "^TWII" else "Yahoo Finance 日線"
    st.caption(market_index_caption(closes.index[-1].date(), history.attrs, source=source))
    if warning := history.attrs.get("quote_warning"):
        st.warning(warning)
    render_chart_workspace(plot, account["id"], f"index:{symbol}", f"{label} K 線與技術指標")


def _render_workbench_portfolio_summary(account, cloud):
    st.subheader("個人資產摘要")
    st.caption("資料來源為雲端投資組合。" if cloud else "資料來源為原有投資組合。")
    try:
        if cloud:
            positions = _read_portfolio_pilot(account)["positions"]
        else:
            uri = Path(DB_FILE).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                positions = _read_legacy_positions(conn, int(account["id"]))
    except (KeyError, ValueError, OverflowError, RuntimeError, sqlite3.Error, requests.RequestException) as error:
        st.warning(failure_message(error, "暫時無法讀取投資組合。"))
        return
    if not positions:
        st.info("目前尚無持倉。")
        return
    assets = build_asset_state(positions)
    total = assets.total
    total_card, coverage_card, stock_card, cash_card = st.columns(4)
    total_card.metric(valuation_total_label(total), format_twd(total.subtotal))
    coverage_card.metric("可估值持倉", f"{total.priced}／{total.count} 筆")
    stock_share = "—"
    cash_share = None
    if not total.incomplete and total.subtotal:
        stock_share = (f"{assets.stock.subtotal / total.subtotal:.2%}"
                       if assets.stock.subtotal is not None else "0.00%")
        if assets.cash.subtotal is not None:
            cash_share = assets.cash.subtotal / total.subtotal
    stock_card.metric("股票市值占比", stock_share)
    render_cash_valuation(cash_card, assets.cash, share=cash_share)
    if total.incomplete:
        st.warning("部分持倉無法估值。暫以可估值部分顯示小計，完整占比待資料補齊。")
    st.caption("依帳本保存的持倉數量、價格與匯率估算。")


def _render_workbench_recent_trades(account):
    st.subheader("最近買賣成交")
    try:
        rows = _read_pilot_trade_entries(account)
    except (RuntimeError, ValueError, TypeError, requests.RequestException) as error:
        st.warning(failure_message(error, "暫時無法讀取最近成交。"))
        return
    if not rows:
        st.info("尚無買賣成交紀錄。")
        return

    columns = ("成交日", "方向", "標的", "原幣", "成交數量", "成交單價")
    display_rows = [_pilot_trade_display(row) for row in rows[:5]]
    st.dataframe([{column: row[column] for column in columns} for row in display_rows],
                 hide_index=True, width="stretch")
    st.caption("依成交日由新到舊，最多顯示 5 筆。完整歷史可在雲端投資組合查閱。")


def _render_workbench_shortcuts(cloud, account):
    st.subheader("研究與策略")
    st.button("個股診斷與 AI 報告", key="workbench_ai", on_click=_open_workbench_module,
              args=("📊 彩色 K 線圖與成交量",), width="stretch")
    st.button("開啟三雷達", key="workbench_radar", on_click=_open_workbench_module,
              args=(RADAR,), width="stretch")
    if feature_enabled("GVI_GRID_WORKSPACE"):
        st.button("開啟智慧網格交易",key="workbench_grid",on_click=_open_workbench_module,
                  args=(GRID_WORKSPACE,),width="stretch")
    else:
        st.button("開啟策略比較", key="workbench_compare", on_click=_open_workbench_module,
                  args=(GRID_COMPARE,), width="stretch")
        st.button("開啟雙策略網格", key="workbench_grid", on_click=_open_workbench_module,
                  args=(DUAL_GRID_MODULE,), width="stretch")
    st.button("開啟雲端投資組合" if cloud else "開啟投資組合",
              key="workbench_portfolio", on_click=_open_workbench_module,
              args=("🧭 投資組合理財",), width="stretch")
    if feature_enabled("GVI_EDUCATION"):
        try:
            progress = request_simulation_rpc(account, "gvi_education_summary", {})
            total, completed = progress["total"], progress["completed"]
            if type(total) is not int or type(completed) is not int or not 0 <= completed <= total:
                raise ServiceReadError()
        except (KeyError, TypeError, ServiceReadError, RuntimeError):
            st.caption("學習進度暫時無法讀取。")
        else:
            if total:
                st.progress(completed / total, text=f"學習進度 {completed}／{total} 課")
        st.button("前往投資教育", key="workbench_education_link", on_click=_open_workbench_module,
                  args=(EDUCATION,), width="stretch")


def _render_workbench_research():
    st.subheader("最近回測")
    history = st.session_state.get("trader_backtest_history", [])
    if history:
        st.dataframe([
            {"標的": row["ticker"], "條件": row["condition"], "週期": row["timeframe"],
             "資料期間": row["period"], "評估": row["status"]}
            for row in reversed(history[-3:])
        ], hide_index=True, width="stretch")
        st.caption("顯示本次登入手動執行的最近 3 項回測條件。")
    else:
        st.info("本次登入尚無回測紀錄。")
    st.button("開啟技術指標回測", key="workbench_backtest",
              on_click=_open_workbench_module, args=("🧪 技術指標自訂策略回測",))


def _render_module_activity(account):
    events = module_events(st.session_state, AccountScope.from_session(account))
    st.caption("本次登入的模組切換紀錄，登出後清除。")
    if not events:
        st.info("本次登入還沒有模組操作紀錄。")
        return
    st.dataframe([{
        "日期與時間（台北）": pd.Timestamp(item.occurred_at).tz_convert("Asia/Taipei").strftime("%Y-%m-%d %H:%M:%S"),
        "原畫面": module_display_name(item.source) or "—",
        "開啟畫面": module_display_name(item.target),
        "狀態": item.status,
    } for item in events], hide_index=True, width="stretch")


def _read_research_workflow_ledger(account, cloud, *, include_snapshots=False):
    if cloud:
        data = _read_portfolio_pilot(account)
        ledger = (data["positions"], data["settings"], "雲端投資組合")
        return (*ledger, data["snapshots"]) if include_snapshots else ledger
    snapshots = ()
    try:
        uri = Path(DB_FILE).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            owner = AccountScope.from_session(account).local_id
            positions = _read_legacy_positions(conn, owner)
            settings = dict(conn.execute(
                "SELECT setting_key, setting_value FROM portfolio_user_settings WHERE user_id=?",
                (owner,),
            ).fetchall())
            if include_snapshots:
                snapshots = tuple(dict(row) for row in conn.execute(
                    "SELECT snapshot_date, total_value_twd FROM portfolio_snapshots WHERE user_id=? ORDER BY id",
                    (owner,),
                ))
    except sqlite3.Error as error:
        raise RuntimeError("Ledger temporarily unavailable") from error
    ledger = (positions, settings, "原有投資組合")
    return (*ledger, snapshots) if include_snapshots else ledger


def read_grid_research_portfolio(account):
    return _read_research_workflow_ledger(account,_is_portfolio_pilot(account),include_snapshots=True)


def _render_hedge_workspace(account, *, grid=False, default_stock=""):
    render_hedge(lambda: _read_research_workflow_ledger(account,_is_portfolio_pilot(account)),
                 grid=grid,default_stock=default_stock,account=account)


def _render_investment_workbench(account, explanation_style):
    backdrop = Path(__file__).resolve().parents[1] / "assets" / "workbench-dawn.webp"
    if backdrop.is_file():
        hero_image = b64encode(backdrop.read_bytes()).decode("ascii")
        st.markdown(
            '<style class="zhengxu-workbench-theme">.st-key-workbench_hero {'
            'background-image: linear-gradient(90deg,#0a2d22eb,#0a2d22ad),'
            f'url("data:image/webp;base64,{hero_image}") !important;'
            '}</style>',
            unsafe_allow_html=True,
        )
    st.markdown("""
        <style class="zhengxu-workbench-theme">
        .st-key-zhengxu_workbench [data-testid="stDataFrame"] [data-testid="stElementToolbar"] {
            display: none !important;
        }
        [data-testid="stMainBlockContainer"] [data-testid="stElementContainer"]:has(.zhengxu-workbench-theme) {
            display: none;
        }
        .st-key-zhengxu_workbench { color: #173b2c; gap: .7rem !important; }
        .st-key-zhengxu_workbench :is(h1, h2, h3, h4) { color: #173b2c !important; }
        .st-key-zhengxu_workbench h3 { font-size: 1.15rem !important; padding: 0 0 .2rem; }
        .st-key-workbench_hero {
            border-radius: 13px; background-color: #123e2c;
            background-size: cover; background-position: center 47%;
        }
        .zhengxu-workbench-hero-copy {
            min-height: 7.1rem; box-sizing: border-box; display: grid;
            align-content: center; gap: .4rem; padding: .85rem 1.6rem;
        }
        .st-key-zhengxu_workbench .zhengxu-workbench-hero-copy h1 {
            color: #fff !important; margin: 0; padding: 0;
            font-size: clamp(1.35rem, 4.7vw, 2rem); line-height: 1.24;
        }
        .st-key-zhengxu_workbench .zhengxu-workbench-hero-copy p {
            color: #f3f8ee !important; margin: 0; font-size: .92rem; line-height: 1.4;
        }
        .st-key-zhengxu_workbench [data-testid="stCaptionContainer"] :is(p, span) {
            color: #486657 !important;
        }
        .st-key-zhengxu_workbench [class*="st-key-workbench_card_"],
        .st-key-zhengxu_workbench [data-testid="stMetric"] {
            background: #fff !important; border: 1px solid #cadcd1 !important;
            box-shadow: none !important; border-radius: 12px !important;
        }
        .st-key-zhengxu_workbench :is([data-testid="stMetricLabel"], [data-testid="stMetricValue"],
                                      [data-testid="stWidgetLabel"]) {
            color: #173b2c !important;
        }
        .st-key-zhengxu_workbench [data-testid="stButton"] button {
            background: #236647 !important; color: #fff !important; box-shadow: none !important;
        }
        .st-key-zhengxu_workbench [data-testid="stButton"] button:focus-visible {
            outline: 3px solid #3f8c64; outline-offset: 3px;
        }
        .st-key-workbench_card_assets { padding: .55rem .85rem !important; gap: .3rem !important; }
        .st-key-workbench_card_assets [data-testid="stMetric"] { padding: .4rem .65rem !important; }
        .st-key-workbench_card_assets [data-testid="stMetricValue"] { font-size: 1.2rem !important; }
        .st-key-workbench_card_market [data-testid="stRadio"] label p { color: #294837 !important; }
        .st-key-workbench_topbar [data-testid="stVerticalBlock"] { gap: .25rem !important; }
        .st-key-workbench_topbar [data-testid="stMetric"] {
            background: transparent !important; border: 0 !important;
            padding: 0 .3rem !important; min-width: 0;
        }
        .st-key-workbench_topbar [data-testid="stMetricValue"] { font-size: 1.05rem !important; }
        .st-key-workbench_topbar [data-testid="stMetricDelta"] { font-size: .72rem !important; }
        .st-key-workbench_topbar [data-testid="stCaptionContainer"] p { font-size: .69rem; }
        .st-key-workbench_topbar [data-testid="stForm"] { padding: 0 !important; }
        .st-key-workbench_topbar [data-testid="stFormSubmitButton"] button {
            background: #164c37 !important; color: #fff !important; border: 1px solid #164c37;
            box-shadow: none !important; min-height: 44px;
            padding: .25rem .65rem !important; font-size: .88rem !important;
        }
        .st-key-workbench_topbar [data-testid="stFormSubmitButton"] button:hover {
            background: #0e3628 !important; color: #fff !important;
        }
        .st-key-workbench_topbar [data-testid="stTextInput"] input {
            background: #fff !important; color: #173b2c !important; border-color: #cadcd1 !important;
        }
        .st-key-workbench_topbar [data-testid="stTextInput"] input::placeholder { color: #516c60 !important; }
        @media (max-width: 768px) {
            :is(.st-key-workbench_personal,.st-key-workbench_middle) [data-testid="stHorizontalBlock"] >
            :is([data-testid="column"], [data-testid="stColumn"]) {
                flex-basis: 100% !important; width: 100% !important; min-width: 100% !important;
            }
            .st-key-workbench_topbar > [data-testid="stHorizontalBlock"] {
                display: grid !important; grid-template-columns: minmax(0, 1fr); gap: .65rem;
            }
            .st-key-workbench_market_cards [data-testid="stHorizontalBlock"] {
                display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .45rem;
            }
            .st-key-workbench_topbar [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
                min-width: 0 !important; width: auto !important;
            }
            .st-key-workbench_market_cards [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
                background: #fff; border: 1px solid #cadcd1; border-radius: 8px;
                padding: .25rem .3rem; box-sizing: border-box;
            }
            .st-key-workbench_market_cards [data-testid="stCaptionContainer"] p {
                line-height: 1.35; overflow-wrap: anywhere;
            }
            .zhengxu-workbench-hero-copy { min-height: 0; padding: .8rem .9rem; }
        }
        </style>
    """, unsafe_allow_html=True)
    cloud = _is_portfolio_pilot(account)
    with st.container(key="zhengxu_workbench"):
        index_histories = {symbol: _market_index_history(symbol) for _, symbol, _ in WORKBENCH_INDEXES}
        _render_workbench_header(index_histories)
        with st.container(key="workbench_hero"):
            st.markdown(
                '<section class="zhengxu-workbench-hero-copy">'
                '<h1>投資工作台</h1><p>正序 · 投資，從理解開始</p></section>',
                unsafe_allow_html=True,
            )
        show_trades = cloud and feature_enabled("GVI_PORTFOLIO_PILOT_TRADE")
        labels = ["總覽", "自選股與回測"]
        if show_trades:
            labels.append("最近成交")
        show_workflow = os.environ.get("GVI_RESEARCH_WORKFLOW_PREVIEW", "1") == "1"
        if show_workflow:
            labels.append(RESEARCH_WORKFLOW_TAB)
        labels.append("本次操作紀錄")
        show_notifications = feature_enabled("GVI_NOTIFICATIONS")
        if show_notifications:
            labels.append("通知")
        pages = st.tabs(labels, key=WORKBENCH_TAB_KEY, on_change="rerun")
        with pages[0]:
            with st.container(border=True, key="workbench_card_assets"):
                _render_workbench_portfolio_summary(account, cloud)
                if explanation_style.startswith("生動童趣"):
                    st.caption("像用帳本上的標價盤點家當。市值會隨價格與匯率變動。")
            with st.container(key="workbench_middle"):
                market, research_tools = st.columns([2.15, 1])
                with market.container(border=True, key="workbench_card_market", height="stretch"):
                    _render_workbench_market_trend(account, index_histories)
                with research_tools.container(border=True, key="workbench_card_tools", height="stretch"):
                    _render_workbench_shortcuts(cloud, account)
        with pages[1]:
            with st.container(key="workbench_personal"):
                watchlist, research = st.columns(2)
                with watchlist.container(border=True, key="workbench_card_watchlist"):
                    _render_workbench_watchlist()
                with research.container(border=True, key="workbench_card_research"):
                    _render_workbench_research()
        if show_trades:
            with pages[2], st.container(border=True, key="workbench_card_trades"):
                _render_workbench_recent_trades(account)
        if show_workflow:
            with pages[labels.index(RESEARCH_WORKFLOW_TAB)]:
                render_research_workflow(account, lambda: _read_research_workflow_ledger(account, cloud))
        with pages[labels.index("本次操作紀錄")]:
            _render_module_activity(account)
        if show_notifications:
            with pages[labels.index("通知")]:
                render_notifications(account, _open_workbench_module)
