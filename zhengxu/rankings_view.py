"""Institutional market flow rankings and historical appearances."""

import pandas as pd
import streamlit as st

from .foundation import AccountScope
from .institutional_market_cache import market_result_complete
from .institutional_source_status import institutional_source_notice
from .result_layout import (
    COMPACT_RESULTS, FULL_RESULTS, choose_compact_result, choose_table_result,
    display_iso_date, with_display_dates,
)

from .rankings_quote_context import LARGE_DAILY_TURNOVER_PERCENT, render_ranking_quote_context

from .market_data import (
    STOCK_NAME_MAP,
    build_institutional_rankings,
    fetch_institutional_market_data,
    institutional_top10_snapshot_date,
    institutional_top10_sort_specs,
    load_institutional_top10_consecutive_appearances,
    load_latest_institutional_top10_snapshot_date,
    save_institutional_top10_snapshot,
)


_STATE_KEY = "institutional_top10_view"


def render_rankings(_render_stock_actions, account):
    owner = AccountScope.from_session(account)
    state = st.session_state.get(_STATE_KEY)
    if not isinstance(state, dict) or state.get("owner") != owner:
        state = {"owner": owner}
        st.session_state[_STATE_KEY] = state

    st.markdown("#### 法人排行")
    st.caption("當日全市場三大法人佔股本比 Top 10")
    st.caption("表格的百分比把法人當日買進、賣出或淨流向，換成相對公司已發行股數的規模，並非法人持股比例。正值代表買進多於賣出，負值代表賣出多於買進。榜單列出淨買超較高、淨賣超較高，以及買進或賣出較活躍的前 10 檔；上市與上櫃採各自官方最新資料日。選取股票後，可即時診斷或加入自訂觀察代碼。")
    st.caption(
        f"法人及股本來源：TWSE、TPEx。★ 表示股數佔股本絕對值達 {LARGE_DAILY_TURNOVER_PERCENT:g}%，"
        "屬於需查證的大幅度單日流量，並非持股變化。可另查同日價格與成交量。"
    )
    st.info("🧠 市場心理重點：榜單名次容易讓人把「排前面」誤認成「比較會漲」。單日交易規模不代表持倉變化或未來方向；先看資料日期，再觀察是否連續出現，以及價格有沒有同步反應。")
    st.caption("載入與篩選只讀取資料，不會寫入追蹤紀錄。按「記錄觀察」才會保存本站共用的公開市場快照，不包含個人持倉或帳號資料。")
    retry = state.get("incomplete", False)
    button_label = "🔄 重試法人 Top 10" if retry else "📊 載入全市場法人 Top 10"
    if st.button(button_label, key='load_inst_top10'):
        with st.spinner("讀取上市、上櫃法人資料及官方已發行股數…"):
            market_trades, market_shares, market_errors = (
                fetch_institutional_market_data(retry=True) if retry else fetch_institutional_market_data()
            )
        incomplete = not market_result_complete((market_trades, market_shares, market_errors))
        ranking_data = build_institutional_rankings(market_trades, market_shares)
        if not ranking_data.empty:
            ranking_data['股票名稱'] = ranking_data.apply(
                lambda row: row.get('股票名稱') if row.get('股票名稱') and row.get('股票名稱') != row.get('股票代碼')
                else STOCK_NAME_MAP.get(f"{row.get('股票代碼')}.TWO" if row.get('市場') == '上櫃' else f"{row.get('股票代碼')}.TW", row.get('股票代碼')),
                axis=1)
        state.update(ranking=ranking_data, errors=tuple(market_errors), incomplete=incomplete,
                     generation=state.get("generation", 0) + 1)
        state.pop("recorded", None)
        if incomplete != retry:
            st.rerun()  # Reflect the retry or recovered button without a second user action.
    if "ranking" in state:
        ranking_data = state["ranking"]
        market_errors = state["errors"]
        if notice := institutional_source_notice(market_errors):
            st.caption(notice)
        if state.get("incomplete"):
            st.caption("可按「重試法人 Top 10」重取資料。若剛重試過，至少等 15 秒再試，避免增加來源負擔。")
        if ranking_data.empty:
            st.info("目前無法取得可排序的法人資料與已發行股數。")
        else:
            ready_day = institutional_top10_snapshot_date(ranking_data)
            if not ready_day:
                st.warning("仍可查閱榜單；上市／上櫃資料不完整或不同日，不能記錄為一份全市場快照。")
            else:
                if st.button(f"記錄觀察（{display_iso_date(ready_day)}）", key="record_inst_top10",
                             disabled=state.get("recorded") == ready_day):
                    saved_day, saved_count = save_institutional_top10_snapshot(ranking_data)
                    if saved_day == ready_day and saved_count > 0:
                        state["recorded"] = ready_day
                    else:
                        st.warning("未能確認觀察紀錄已保存，可再次選擇「記錄觀察」。")
                if state.get("recorded") == ready_day:
                    st.success(f"{display_iso_date(ready_day)} 已有觀察紀錄；同一天不會重複記錄。")
            top10_snapshot_date = load_latest_institutional_top10_snapshot_date()
            layout = st.radio("法人榜單顯示", (COMPACT_RESULTS, FULL_RESULTS),
                              key="inst_top10_layout", horizontal=True)
            generation = state.get("generation", 0)
            investor_tabs = st.tabs(['外資', '投信', '自營商'])
            for investor, investor_tab in zip(('外資', '投信', '自營商'), investor_tabs):
                with investor_tab:
                    ranks_tab, streak_tab = st.tabs(("當日榜單", "連續上榜"))
                    with ranks_tab:
                        sort_specs = institutional_top10_sort_specs(investor)
                        if layout == COMPACT_RESULTS:
                            active = st.selectbox(
                                "榜單類型", tuple(range(len(sort_specs))),
                                format_func=lambda i: sort_specs[i][2],
                                key=f"inst_top10_type_{investor}",
                            )
                            visible_specs = [(active, sort_specs[active])]
                        else:
                            visible_specs = list(enumerate(sort_specs))
                        for index, (column, ascending, title) in visible_specs:
                            ranked = ranking_data.dropna(subset=[column]).sort_values(column, ascending=ascending).head(10)
                            show = ranked[['股票代碼', '股票名稱', '市場', '資料日期', column]].rename(columns={column:'佔股本比(%)'})
                            show_display = with_display_dates(show, ("資料日期",))
                            show_display['佔股本比(%)'] = show_display['佔股本比(%)'].map(
                                lambda value: (f"{value:+.4f}%" + (" ★" if abs(value) >= LARGE_DAILY_TURNOVER_PERCENT else ""))
                                if pd.notna(value) else "—"
                            )
                            st.markdown(f"**{title} Top 10**")
                            if layout == COMPACT_RESULTS:
                                selected_row = choose_compact_result(
                                    show_display, key=f"inst_card_{investor}_{index}:{generation}",
                                    label="選擇要查看的法人榜單標的", position=True,
                                    title_fields=("股票代碼", "股票名稱", "佔股本比(%)"),
                                    primary=("股票代碼", "股票名稱", "佔股本比(%)", "資料日期"),
                                )
                            else:
                                selected_row = choose_table_result(
                                    show_display, key=f"inst_top10_{investor}_{index}:{generation}", pin="股票代碼",
                                )
                            if selected_row is not None:
                                chosen = show.iloc[selected_row]
                                ticker_suffix = ".TWO" if str(chosen["市場"]) == "上櫃" else ".TW"
                                selected_ticker = f"{chosen['股票代碼']}{ticker_suffix}"
                                action_key = f"inst_action_{investor}_{index}"
                                if st.toggle("查同日價格與成交量",
                                             key=f"inst_quote_{investor}_{index}:{generation}:{selected_ticker}"):
                                    render_ranking_quote_context(selected_ticker, chosen)
                                _render_stock_actions(selected_ticker, str(chosen["股票名稱"]), action_key)
                    with streak_tab:
                        st.markdown("#### 🔁 連續出現在 Top 10 的個股")
                        st.caption(
                            "同一法人、同一榜單類型，連續出現在本系統已保存的不同全市場資料快照中才列出。"
                            "只計已記錄快照，不代表每個交易日都完整記錄；本功能啟用前的日期不會補造。"
                        )
                        if top10_snapshot_date:
                            st.caption(f"最近已保存的觀察快照：{display_iso_date(top10_snapshot_date)}。")
                        streak_rows = load_institutional_top10_consecutive_appearances(investor, top10_snapshot_date)
                        if streak_rows.empty:
                            st.info("目前沒有可顯示的連續上榜紀錄。只有按「記錄觀察」保存的快照才會納入。")
                        else:
                            streak_display = with_display_dates(
                                streak_rows, ("起始快照日", "最近快照日", "本次資料日期"),
                            )
                            streak_display['佔股本比(%)'] = streak_display['佔股本比(%)'].map(
                                lambda value: f"{value:+.4f}%" if pd.notna(value) else "—"
                            )
                            if layout == COMPACT_RESULTS:
                                choose_compact_result(
                                    streak_display, key=f"inst_streak_{investor}:{generation}",
                                    label="選擇要查看的連續上榜紀錄",
                                    title_fields=("股票代碼", "股票名稱", "榜單類型", "連續已記錄快照數"),
                                    primary=("股票代碼", "股票名稱", "佔股本比(%)", "連續已記錄快照數",
                                             "本次資料日期", "最近快照日"),
                                )
                            else:
                                st.dataframe(streak_display, width="stretch", hide_index=True)
