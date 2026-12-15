"""Institutional market flow rankings and historical appearances."""

import pandas as pd
import streamlit as st

from .foundation import AccountScope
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

    st.markdown("#### 當日全市場三大法人佔股本比 Top 10")
    st.caption("表格的百分比把法人當日買進、賣出或淨流向，換成相對公司已發行股數的規模，並非法人持股比例。正值代表買進多於賣出，負值代表賣出多於買進。榜單列出淨買超較高、淨賣超較高，以及買進或賣出較活躍的前 10 檔；上市與上櫃採各自官方最新資料日。點選股票列，可選擇即時診斷或加入自訂觀察代碼。")
    st.info("🧠 **市場心理重點：**榜單名次容易讓人把「排前面」誤認成「比較會漲」。單日交易規模不代表持倉變化或未來方向；先看資料日期，再觀察是否連續出現，以及價格有沒有同步反應。")
    st.caption("載入與篩選只讀取資料，不會寫入追蹤紀錄。按「記錄觀察」才會保存本站共用的公開市場快照，不包含個人持倉或帳號資料。")
    if st.button("📊 載入全市場法人 Top 10", key='load_inst_top10'):
        with st.spinner("讀取上市、上櫃法人資料及官方已發行股數…"):
            market_trades, market_shares, market_errors = fetch_institutional_market_data()
        ranking_data = build_institutional_rankings(market_trades, market_shares)
        if not ranking_data.empty:
            ranking_data['股票名稱'] = ranking_data.apply(
                lambda row: row.get('股票名稱') if row.get('股票名稱') and row.get('股票名稱') != row.get('股票代碼')
                else STOCK_NAME_MAP.get(f"{row.get('股票代碼')}.TWO" if row.get('市場') == '上櫃' else f"{row.get('股票代碼')}.TW", row.get('股票代碼')),
                axis=1)
        state.update(ranking=ranking_data, errors=tuple(market_errors))
        state.pop("recorded", None)
    if "ranking" in state:
        ranking_data = state["ranking"]
        market_errors = state["errors"]
        if ranking_data.empty:
            st.info("目前無法取得可排序的法人資料與已發行股數。")
        else:
            ready_day = institutional_top10_snapshot_date(ranking_data)
            if not ready_day:
                st.warning("仍可查閱榜單；上市／上櫃資料不完整或不同日，不能記錄為一份全市場快照。")
            else:
                if st.button(f"記錄觀察（{ready_day}）", key="record_inst_top10",
                             disabled=state.get("recorded") == ready_day):
                    saved_day, saved_count = save_institutional_top10_snapshot(ranking_data)
                    if saved_day == ready_day and saved_count > 0:
                        state["recorded"] = ready_day
                    else:
                        st.warning("未能確認觀察紀錄已保存，可再次選擇「記錄觀察」。")
                if state.get("recorded") == ready_day:
                    st.success(f"{ready_day} 已有觀察紀錄；同一天不會重複記錄。")
            top10_snapshot_date = load_latest_institutional_top10_snapshot_date()
            investor_tabs = st.tabs(['外資', '投信', '自營商'])
            for investor, investor_tab in zip(('外資', '投信', '自營商'), investor_tabs):
                with investor_tab:
                    ranks_tab, streak_tab = st.tabs(("當日榜單", "連續上榜"))
                    with ranks_tab:
                        sort_specs = institutional_top10_sort_specs(investor)
                        ranking_cols = st.columns(2)
                        for index, (column, ascending, title) in enumerate(sort_specs):
                            ranked = ranking_data.dropna(subset=[column]).sort_values(column, ascending=ascending).head(10)
                            show = ranked[['股票代碼', '股票名稱', '市場', '資料日期', column]].rename(columns={column:'佔股本比(%)'})
                            show_display = show.copy()
                            show_display['佔股本比(%)'] = show_display['佔股本比(%)'].apply(
                                lambda value: f"{value:+.4f}%" if pd.notna(value) else "—"
                            )
                            with ranking_cols[index % 2]:
                                st.markdown(f"**{title} Top 10**")
                                table_key = f"inst_top10_{investor}_{index}"
                                top_event = st.dataframe(
                                    show_display,
                                    use_container_width=True,
                                    hide_index=True,
                                    key=table_key,
                                    on_select="rerun",
                                    selection_mode="single-row",
                                )
                                top_rows = list(top_event.selection.rows)
                                if top_rows and 0 <= int(top_rows[0]) < len(show):
                                    chosen = show.iloc[int(top_rows[0])]
                                    ticker_suffix = ".TWO" if str(chosen["市場"]) == "上櫃" else ".TW"
                                    selected_ticker = f"{chosen['股票代碼']}{ticker_suffix}"
                                    action_key = f"inst_action_{investor}_{index}"
                                    _render_stock_actions(selected_ticker, str(chosen["股票名稱"]), action_key)
                    with streak_tab:
                        st.markdown("#### 🔁 連續出現在 Top 10 的個股")
                        st.caption(
                            "同一法人、同一榜單類型，連續出現在本系統已保存的不同全市場資料快照中才列出。"
                            "只計已記錄快照，不代表每個交易日都完整記錄；本功能啟用前的日期不會補造。"
                        )
                        if top10_snapshot_date:
                            st.caption(f"最近已保存的觀察快照：{top10_snapshot_date}。")
                        streak_rows = load_institutional_top10_consecutive_appearances(investor, top10_snapshot_date)
                        if streak_rows.empty:
                            st.info("目前沒有可顯示的連續上榜紀錄。只有按「記錄觀察」保存的快照才會納入。")
                        else:
                            streak_display = streak_rows.copy()
                            streak_display['佔股本比(%)'] = streak_display['佔股本比(%)'].map(
                                lambda value: f"{value:+.4f}%" if pd.notna(value) else "—"
                            )
                            st.dataframe(streak_display, use_container_width=True, hide_index=True)
        if market_errors:
            st.caption("部分官方來源未能連線：" + "；".join(market_errors[:2]))
