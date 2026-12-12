"""Show exchange valuation reports in the stock research workspace."""

from datetime import datetime
import re

import streamlit as st

from .foundation import AccountScope, feature_enabled
from .official_close import TAIPEI
from .research_handoff import VALUATION_HANDOFF_KEY, open_research_with_evidence
from .taiwan_valuation_history import FIRST_DAYS, TPEX_PAGE, TWSE_PAGE, read_historical_valuations


STATE = "workbench_valuation_report"


def _open_valuation_research(owner, report):
    open_research_with_evidence(st.session_state, VALUATION_HANDOFF_KEY, owner, report)


def render_taiwan_valuation_history(account):
    if not feature_enabled("GVI_TAIWAN_VALUATION_HISTORY"):
        return
    owner = AccountScope.from_session(account) if account else None
    snapshot = st.session_state.get(STATE)
    if snapshot and snapshot[0]!=owner:
        st.session_state.pop(STATE,None)
        snapshot = None
    today = datetime.now(TAIPEI).date()
    with st.expander("查詢臺灣歷史估值報表"):
        st.caption("指定交易日期查看原表本益比、股價淨值比及殖利率。以本次取得時間標示來源。")
        with st.form("workbench_valuation_dates"):
            left, right = st.columns(2)
            symbols = left.text_input("股票（最多六檔）",placeholder="2330.TW, 3293.TWO",max_chars=120)
            day = right.date_input("臺灣報表日期",value=today,min_value=min(FIRST_DAYS.values()),max_value=today)
            submitted = st.form_submit_button("查詢歷史估值")
        if submitted:
            requested = tuple(dict.fromkeys(value.upper() for value in re.split(r"[,，、\s]+",symbols) if value))
            try:
                results = read_historical_valuations(day,requested)
            except ValueError as error:
                st.warning(str(error))
                if snapshot and snapshot[1]==day and tuple(ticker for ticker,_ in snapshot[2])==requested:
                    snapshot = (*snapshot[:3],True)
                    st.session_state[STATE] = snapshot
                else:
                    st.session_state.pop(STATE,None)
                    snapshot = None
            else:
                snapshot = (owner,day,results,False)
                st.session_state[STATE] = snapshot
        if snapshot is None:
            return
        _, selected_day, results, stale = snapshot
        if stale:
            st.info("沿用本次登入中相同日期及標的的最近有效報表。")
        available = {ticker:report for ticker,report in results if report is not None}
        missing = [ticker for ticker,report in results if report is None]
        if available:
            st.dataframe([{
                "標的":report.symbol,"名稱":report.name,"報表日期":report.trading_date,
                "收盤價（TWD）":_display(report.close_twd),"本益比":_display(report.pe),
                "股價淨值比":_display(report.pb),"殖利率（%）":_display(report.dividend_yield_pct),
                "每股股利（TWD）":_display(report.dividend_twd),"股利年度（原表）":report.dividend_year,
                "財報年季（原表）":report.filing_quarter,"取得時間（臺灣）":report.observed_at.astimezone(TAIPEI),
                "來源":report.source_url,
            } for report in available.values()],hide_index=True,width="stretch",column_config={
                "來源":st.column_config.LinkColumn("來源",display_text="查看當日報表"),
            })
            st.caption("報表日期及小數精度依各市場原表。取得時間以平台本次查詢為準。")
            if owner is not None:
                selected = st.selectbox("接續研究的估值標的",tuple(available))
                st.button("附加估值至研究工作流",key="workbench_valuation_continue",
                          on_click=_open_valuation_research,args=(owner,available[selected]))
        if missing:
            st.info(f"{selected_day} 的報表沒有 {'、'.join(missing)} 的紀錄。")
        st.markdown(f"[證交所歷史估值報表]({TWSE_PAGE}) · [櫃買中心歷史估值報表]({TPEX_PAGE})")


def _display(value):
    return None if value is None else format(value,"f")
