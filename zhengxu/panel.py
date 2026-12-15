"""Shared analysis controls and dispatch to the active research view."""

import html
import streamlit as st

from .chart_quotes import CALENDAR_PERIODS
from .foundation import feature_enabled
from .structure_reference_view import render_structure_reference

from .backtest_view import (
    render_backtest,
)
from .chart_tools import (
    _render_metric_glossary,
)
from .chart_view import (
    render_chart,
)
from .chip_view import (
    render_chip_flow,
)
from .comparison_view import (
    render_comparison,
)
from .dividend import (
    render_dividend_tab,
)
from .dual_grid_view import (
    render_dual_grid,
)
from .explanations import (
    _render_market_psychology_guide,
)
from .grid_view import (
    render_grid,
)
from .institutional_view import (
    render_institutional,
)
from .legacy_portfolio_view import (
    render_legacy_portfolio,
)
from .market_data import (
    TRADER_WATCHLIST_DEFAULTS,
    _render_market_overview,
)
from .module_registry import RADAR, module_display_name
from .radar_view import (
    radar_action_is_current,
    render_radar,
)
from .rankings_view import (
    render_rankings,
)
from .research_ai import (
    get_openai_secret_values,
)
from .stock_diagnosis import (
    render_stock_diagnosis,
)
from .workbench import (
    _jump_to_stock_diagnosis,
)


def _clear_user_ai_keys(state):
    for key in ("gemini_api_key_input", "openai_api_key_input"):
        state.pop(key, None)


def render_analysis(auth_user, selected_stock, selected_module, explanation_style, *, show_title=True):
    def _queue_observer_ticker(ticker, notice_key):
        ticker = str(ticker).strip().upper()
        existing = [str(code).strip().upper()
                    for code in st.session_state.get("trader_watchlist_values", TRADER_WATCHLIST_DEFAULTS)]
        if ticker in existing:
            st.session_state[notice_key] = f"{ticker} 已在操盤手自訂觀察名單中。"
            return
        try:
            empty_index = existing.index("")
        except ValueError:
            st.session_state[notice_key] = "自訂觀察代碼欄位已滿，請先清出一格再加入。"
            return
        existing[empty_index] = ticker
        st.session_state["trader_watchlist_values"] = existing
        st.session_state["trader_watchlist_sync_needed"] = True
        st.session_state[notice_key] = f"已將 {ticker} 加入操盤手自訂觀察代碼。"

    def _apply_stock_action(key_prefix, ticker, action, *args):
        if key_prefix.startswith("stock_screen_selected:") and not radar_action_is_current(
            st.session_state, key_prefix, ticker
        ):
            st.session_state["stock_screen_stale_action"] = True
            return
        action(ticker, *args)

    def _render_stock_actions(ticker, stock_name, key_prefix):
        radar = key_prefix.startswith("stock_screen_selected:")
        st.caption(f"已選取：{stock_name}（{ticker}）。選擇要開啟的功能：")
        action_cols = st.columns(2)
        with action_cols[0]:
            st.button(
                f"🔍 使用個股即時診斷（{ticker}）" if radar else "🔍 使用個股即時診斷",
                key=f"{key_prefix}_diagnose",
                on_click=_apply_stock_action,
                args=(key_prefix, ticker, _jump_to_stock_diagnosis),
                use_container_width=True,
            )
        with action_cols[1]:
            notice_key = f"observer_action_notice_{key_prefix}"
            st.button(
                f"➕ 加入自訂觀察代碼（{ticker}）" if radar else "➕ 加入自訂觀察代碼",
                key=f"{key_prefix}_watch",
                on_click=_apply_stock_action,
                args=(key_prefix, ticker, _queue_observer_ticker, notice_key),
                use_container_width=True,
            )
        notice = st.session_state.pop(f"observer_action_notice_{key_prefix}", None)
        if notice:
            st.info(notice)

    if show_title:
        st.markdown(
            '<section class="zhengxu-module-hero">'
            f'<h1>{html.escape(module_display_name(selected_module))}</h1></section>',
            unsafe_allow_html=True,
        )

    if selected_module == "🧭 投資組合理財":
        _render_market_psychology_guide(st, selected_module, explanation_style)
        render_legacy_portfolio(_render_stock_actions, auth_user, open_chart=_jump_to_stock_diagnosis)
        return

    if selected_module == "📊 當日全市場三大法人佔股本比 Top 10":
        # Stock diagnosis refreshes a separate cache. Do not execute it
        # in a hidden tab on a page explicitly intended for read-only browsing.
        rankings_tab, help_tab = st.tabs(("法人榜單", "使用說明"))
        with rankings_tab:
            render_rankings(_render_stock_actions, auth_user)
        with help_tab:
            _render_market_psychology_guide(st, selected_module, explanation_style)
            st.caption("要分析個股，請在榜單選取一列，再按「使用個股即時診斷」。")
        return

    primary_labels = {
        "📊 彩色 K 線圖與成交量": "K 線與指標",
        "📦 籌碼流向參考": "籌碼分析",
        "🤖 網格自動生成器": "網格規劃",
        "⚖️ 網格／持有／定期定額比較": "策略比較",
        "🧪 技術指標自訂策略回測": "回測",
        "💸 配息複利策略": "配息策略",
        "🧠 智慧型雙策略網格系統": "雙策略網格",
        RADAR: "雷達選股",
        "🏦 台股三大法人獨立選股策略": "法人篩選",
    }
    chart_page = selected_module == "📊 彩色 K 線圖與成交量"
    main_view, data_view, help_view = st.tabs((
        primary_labels[selected_module], "個股研究與 AI" if chart_page else "行情與資料", "使用說明",
    ))
    radar_page = selected_module == RADAR
    show_market_overview = chart_page or radar_page or selected_module == "📦 籌碼流向參考"
    with data_view:
        market_indexes = _render_market_overview() if show_market_overview else None

    with help_view:
        if chart_page or radar_page or selected_module in {
            "🧪 技術指標自訂策略回測",
            "💸 配息複利策略",
        }:
            _render_metric_glossary(st)

        _render_market_psychology_guide(st, selected_module, explanation_style)

    st.sidebar.markdown("### 🧠 系統 API 金鑰設定")
    st.sidebar.caption(
        "自行輸入的金鑰只保留在目前 Streamlit 工作階段，不寫入正序的帳本或帳號資料庫。"
        "執行分析時傳給所選供應商驗證；可按下方按鈕清除，登出也會清除。"
        "此按鈕不移除管理員配置的伺服器金鑰，也不刪除已產生或保存的分析。"
    )
    st.sidebar.button("清除本次輸入的 API 金鑰", key="clear_user_ai_keys",
                      on_click=_clear_user_ai_keys, args=(st.session_state,))
    api_key_input = ""
    try:
        if "GEMINI_API_KEY" in st.secrets and st.secrets["GEMINI_API_KEY"].strip() != "":
            api_key_input = st.secrets["GEMINI_API_KEY"].strip()
            st.sidebar.success("🔒 Gemini API 金鑰已使用管理員設定")
    except Exception:
        pass

    if not api_key_input:
        api_key_input = st.sidebar.text_input(
            "請輸入您的 Gemini API Key：", type="password", key="gemini_api_key_input"
        )

    openai_api_key_input, secret_openai_model = get_openai_secret_values(st.secrets)
    if openai_api_key_input:
        st.sidebar.success("🔒 ChatGPT API 金鑰已使用管理員設定")
    else:
        openai_api_key_input = st.sidebar.text_input(
            "請輸入您的 ChatGPT API Key：", type="password", key="openai_api_key_input"
        )
    openai_model_input = st.sidebar.text_input(
        "ChatGPT 模型名稱", value=secret_openai_model, key="openai_model_input",
        help="預設為 gpt-5.5；若您的 API 帳號沒有此模型權限，可改成帳號可用的模型。",
    ).strip() or "gpt-5.5"
    st.sidebar.caption("ChatGPT API 使用量依 OpenAI API 帳戶計費；ChatGPT 訂閱不包含 API 額度。")

    chart_controls = main_view.container() if chart_page else st.sidebar
    chart_controls.markdown("### 🎛️ 看盤資料設定")
    selected_tf = chart_controls.selectbox("⏱️ 看盤 K 線時間軸級別", options=["1分鐘", "5分鐘", "30分鐘", "60分鐘", "1日", "1週", "1個月", "1季", "半年", "1年"], index=4, key="research_chart_timeframe")
    chart_controls.caption(f"目前圖表週期：{selected_tf}")
    if chart_page or radar_page:
        chart_controls.caption("Yahoo Finance／yfinance 為非官方行情管道，可能延遲、缺漏或受查詢速率與資料授權限制；用途擴大前應核對來源條款。")
    tf_mapping = {
        "1分鐘": {"p": "7d", "i": "1m"}, "5分鐘": {"p": "7d", "i": "5m"}, "30分鐘": {"p": "30d", "i": "30m"}, "60分鐘": {"p": "60d", "i": "60m"},
        "1日": {"p": "2y", "i": "1d"}, "1週": {"p": "5y", "i": "1wk"}, "1個月": {"p": "max", "i": "1mo"},
        **{label: {"p": "max", "i": "1mo", "calendar_months": months}
           for label, months in CALENDAR_PERIODS.items()},
    }
    cfg = tf_mapping[selected_tf]

    with chart_controls, st.expander("📈 K 線常用技術指標", expanded=False):
        selected_chart_indicators = st.multiselect(
            "顯示在 K 線圖下方",
            options=[
                "KD", "MACD", "RSI", "BIAS（乖離率）", "ATR（波動幅度）",
                "OBV（能量潮）", "CCI（順勢指標）", "ADX（趨勢強度）",
            ],
            default=[],
            key=f"chart_technical_indicators_{auth_user['id']}",
            help="可複選；KD、MACD、RSI、BIAS、ATR、OBV、CCI、ADX 會各自顯示在 K 線下方，不會改變選股條件。",
        )
        selected_chart_overlays = st.multiselect(
            "疊加在 K 線／成交量圖",
            options=["布林通道（20，±2 標準差）", "EMA 12", "EMA 26", "成交量均線（20）"],
            default=[],
            key=f"chart_technical_overlays_{auth_user['id']}",
            help="布林通道與 EMA 疊在價格 K 線上；成交量均線疊在成交量柱上。",
        )
        st.caption(
            "KD 看短線區間；MACD 看趨勢動能；RSI／CCI 看漲跌力道；BIAS 看價格偏離均線的幅度；"
            "ATR 看波動大小；OBV 看量價累積；ADX 看趨勢強弱。週期依目前 K 線級別計算，指標不是單獨買賣訊號。"
        )

    with chart_controls, st.expander("🛠️ 均線指標快速視窗設定", expanded=False):
        preset_ma = st.selectbox("📊 選擇均線快捷套組", options=["標準視窗 (5日 / 10日 / 20日)", "極短線 (3日 / 5日 / 10日)", "波段趨勢 (20日 / 60日 / 120日)", "自訂均線配置"], index=0)
        default_days = [5, 10, 20, 60, 240] if preset_ma == "標準視窗 (5日 / 10日 / 20日)" else ([3, 5, 10, 20, 60] if preset_ma == "極短線 (3日 / 5日 / 10日)" else [20, 60, 120, 240, 500])
        default_actives = [True, True, True, False, False]
        personal_ma_configs = []
        default_colors = ["#FF5733", "#33FF57", "#3357FF", "#F3FF33", "#FF33F3"]

        for i in range(1, 6):
            col_show, col_p, col_c = st.columns([0.8, 1.4, 0.8])
            with col_show: is_active = st.checkbox(f"MA{i}", value=default_actives[i-1], key=f"ma_active_{i}")
            with col_p: ma_p = st.number_input(f"天數{i}", min_value=1, max_value=500, value=int(default_days[i-1]), label_visibility="collapsed", key=f"personal_ma_p_{i}")
            with col_c: ma_c = str(st.color_picker(f"C{i}", value=default_colors[i-1], label_visibility="collapsed", key=f"personal_ma_c_{i}"))
            if is_active: personal_ma_configs.append({"period": int(ma_p), "color": ma_c})

    chart_area = main_view.container() if chart_page else None
    with data_view:
        df_chart, c_name, change_pct, date_strings, vol_ratio, price_val, grid_advice_metrics, is_tw_stock = render_stock_diagnosis(
            api_key_input, auth_user, cfg, explanation_style, market_indexes, openai_api_key_input,
            openai_model_input, selected_stock, selected_tf, show_tactical_panel=chart_page,
            show_official_close=chart_page, show_radar_comparison=chart_page or radar_page,
            show_stock_research=chart_page,
        )

    with main_view:
        if df_chart is None or df_chart.empty:
            if selected_module in ["📊 彩色 K 線圖與成交量", "📦 籌碼流向參考", "🤖 網格自動生成器", "⚖️ 網格／持有／定期定額比較", "🧪 技術指標自訂策略回測", "💸 配息複利策略", "🧠 智慧型雙策略網格系統"]:
                st.error(f"❌ 無此標的或無法取得數據：【{selected_stock}】，請檢查股票代碼是否正確。")
        else:
            if chart_area is not None:
                with chart_area:
                    render_chart(auth_user, c_name, change_pct, date_strings, df_chart, personal_ma_configs, selected_chart_indicators, selected_chart_overlays, selected_stock, selected_tf, vol_ratio)
                    if feature_enabled("GVI_STRUCTURE_REFERENCE"):
                        render_structure_reference(auth_user,selected_stock)
            if selected_module == '💸 配息複利策略':
                render_dividend_tab(st, default_ticker=selected_stock)
            if selected_module == '📦 籌碼流向參考':
                render_chip_flow(auth_user, df_chart, selected_stock, selected_tf)
            if selected_module == '🧠 智慧型雙策略網格系統':
                render_dual_grid(auth_user, selected_stock)
            if selected_module == '🤖 網格自動生成器':
                render_grid(price_val, selected_stock)
            if selected_module == '⚖️ 網格／持有／定期定額比較':
                render_comparison(c_name, date_strings, df_chart, selected_tf, is_tw_stock=is_tw_stock)
            if selected_module == '🧪 技術指標自訂策略回測':
                render_backtest(c_name, cfg, df_chart, explanation_style, grid_advice_metrics, is_tw_stock, selected_stock, selected_tf)


        if selected_module == RADAR:
            render_radar(_render_stock_actions, cfg, explanation_style, selected_tf)
        if selected_module == '🏦 台股三大法人獨立選股策略':
            render_institutional()
