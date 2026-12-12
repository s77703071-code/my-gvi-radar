"""Display cross-stock tests in the technical backtest module."""

from datetime import datetime, timedelta
import json
import re
from zoneinfo import ZoneInfo

import streamlit as st

from .foundation import AccountScope, feature_enabled
from .research_handoff import MULTI_SYMBOL_HANDOFF_KEY, open_research_with_evidence
from .strategy_panel_evidence import capture_multi_symbol_study
from .strategy_panel_study import MIN_TRADES, StudyCosts, run_multi_symbol_study
from .strategy_regimes import MIN_SAMPLE


STUDY_STATE = "workbench_multi_symbol_study"


def _show_market_regimes(result):
    market = result.get("market_regimes")
    if not market:
        return
    with st.expander("按市場走勢比較樣本外績效"):
        if market["status"] != "available":
            st.info(f'未取得 {market["index"]} 的完整收盤資料，暫無市場走勢分組。')
            return
        st.caption(f'以 {market["index"]} 前一交易日收盤時可知的 {market["lookback"]} 日變動分組。'
                   f'漲跌達 {market["boundary"]:.0%} 為上行或下行，其餘為盤整。'
                   f'每組至少 {MIN_SAMPLE} 日才列日均報酬，持倉沿用原樣本外回測。')
        st.dataframe([{
            "標的": item["symbol"], "指數走勢": row["regime"], "日數": row["sessions"],
            "策略日均含息 (%)": _percentage(row["strategy_mean"]),
            "持有日均含息 (%)": _percentage(row["benchmark_mean"]),
            "日均超額（百分點）": _percentage(row["excess_mean"]),
        } for item in result["validation"] for row in item["normal"]["market_regimes"]],
            hide_index=True, width="stretch")


def _percentage(value):
    return None if value is None else value * 100


def _show_results(result):
    st.caption(f'行情與公司事件 · Yahoo Finance · 取得時間基準 {result["checked_through"]} · 規則 {result["version"]}')
    for key, label in (("selection", "樣本內"), ("holdout", "樣本外")):
        span = result[key]
        st.text(f'{label} {span["from"]} 至 {span["through"]} · {span["sessions"]} 個共同交易日')
    with st.expander("樣本內各策略比較"):
        st.dataframe([{
            "策略": row["strategy"], "達挑選條件": row["eligible"], "逐檔最少交易數": row["lowest_trade_count"],
            "平均含息報酬 (%)": row["average_return"] * 100, "平均基準報酬 (%)": row["average_benchmark"] * 100,
            "平均超額報酬 (%)": row["average_excess"] * 100, "最深回撤 (%)": row["deepest_mdd"] * 100,
        } for row in result["candidates"]], hide_index=True, width="stretch")
    if result["selected"]:
        st.markdown(f'**樣本外驗證 · {result["selected"]}**')
        st.text(result["rules"])
        rows = []
        for check in result["validation"]:
            for label, key in (("原滑價", "normal"), ("較高滑價", "higher_slippage")):
                line = check[key]
                if line is None:
                    continue
                strategy, benchmark = line["strategy"], line["benchmark"]
                rows.append({
                    "標的": check["symbol"], "成本情境": label, "交易數": line["trades"],
                    "策略含息報酬 (%)": strategy["return"] * 100, "策略最大回撤 (%)": strategy["mdd"] * 100,
                    "策略夏普值": strategy["sharpe"], "持有含息報酬 (%)": benchmark["return"] * 100,
                    "持有最大回撤 (%)": benchmark["mdd"] * 100, "持有夏普值": benchmark["sharpe"],
                })
        st.dataframe(rows, hide_index=True, width="stretch")
        st.caption("夏普值以日報酬年化，無風險利率採 0%。缺少可估波動時顯示空值。")
        _show_market_regimes(result)
    else:
        st.info(f"樣本內須逐檔至少 {MIN_TRADES} 筆交易且平均含息超額報酬為正。本次未選出共同策略。")
    costs = result["costs"]
    st.caption(f'每邊手續費 {costs["fee"]:.4g}%、賣出交易稅 {costs["sell_tax"]:.4g}%、'
               f'每邊滑價 {costs["slip"]:.4g}%，敏感度情境每邊滑價 {costs["stress_slip"]:.4g}%。')
    st.caption("指標訊號收盤確認後以次日開盤試算，保護性停損停利沿用原回測規則，"
               "期末未平倉以收盤估值。買進持有以各段首日開盤進場。"
               "股息以稅前權利計入，未再投入。試算允許零碎股，未模擬漲跌停及交割規則。"
               "股票清單由研究者選定，結果受樣本選擇影響。")
    if tpex := result.get("tpex_calendar"):
        if tpex["sole_market"]:
            st.markdown("共同交易日與市場分組採櫃買指數，逐檔核對上櫃成交。 [櫃買指數月資料](https://www.tpex.org.tw/zh-tw/indices/stock-index/industrial/inxh.html)")
        else:
            st.markdown("臺股共同交易日採證交所參照日曆，上櫃標的另與櫃買指數及個股成交報表比對。 [上櫃個股日成交資訊](https://www.tpex.org.tw/zh-tw/mainboard/trading/info/stock-pricing.html)")
    elif result["calendar_sources"]:
        st.markdown("臺灣交易日依交易日曆與證交所開休市公告共同核對。 [證交所市場開休市日期](https://www.twse.com.tw/zh/trading/holiday.html)")
    st.download_button("下載比較結果 JSON", json.dumps(result, ensure_ascii=False, allow_nan=False),
                       file_name="zhengxu-strategy-study.json", mime="application/json")


def _open_workflow_from_study(owner, result, symbol):
    evidence = capture_multi_symbol_study(result, symbol)
    open_research_with_evidence(st.session_state, MULTI_SYMBOL_HANDOFF_KEY, owner, evidence)


def render_multi_symbol_study(account, selected_stock, is_taiwan):
    if not feature_enabled("GVI_MULTI_SYMBOL_STRATEGY_STUDY"):
        return
    owner = AccountScope.from_session(account) if account else None
    prior = st.session_state.get(STUDY_STATE)
    if prior and prior["owner"] != owner:
        st.session_state.pop(STUDY_STATE, None)
        prior = None
    yesterday = datetime.now(ZoneInfo("Asia/Taipei")).date() - timedelta(days=1)
    with st.expander("多標的策略驗證"):
        st.caption("前 70% 比較既有策略，後 30% 只驗證同一個選定的策略。每檔使用相同交易日與費用。")
        with st.form("workbench_multi_symbol_form"):
            tickers = st.text_input("同市場股票代碼（2 至 5 檔）", value=selected_stock, max_chars=100,
                                    placeholder="2330.TW, 2454.TW")
            dates = st.date_input("共同比較期間", value=(yesterday - timedelta(days=4 * 365), yesterday),
                                  max_value=yesterday)
            left, middle, right = st.columns(3)
            fee = left.number_input("每邊手續費（%）", 0.0, 5.0, 0.1425 if is_taiwan else 0.0, step=0.01, format="%.4f")
            tax = middle.number_input("賣出交易稅（%）", 0.0, 5.0, 0.3 if is_taiwan else 0.0)
            slip = right.number_input("每邊滑價（%）", 0.0, 5.0, 0.05, step=0.01)
            run = st.form_submit_button("驗證多標的策略")
        if run:
            st.session_state.pop(STUDY_STATE, None)
            prior = None
            try:
                if not isinstance(dates, (list, tuple)) or len(dates) != 2:
                    raise ValueError("請選取完整的起迄日期。")
                symbols = tuple(item for item in re.split(r"[,，、\s]+", tickers.strip()) if item)
                with st.spinner("核對交易日並比較策略…"):
                    result = run_multi_symbol_study(symbols, *dates, StudyCosts(fee, tax, slip))
                prior = {"owner": owner, "result": result}
                st.session_state[STUDY_STATE] = prior
            except ValueError as error:
                st.warning(str(error))
        if prior:
            result = prior["result"]
            _show_results(result)
            if owner is not None:
                symbols = result["symbols"]
                anchor = st.selectbox("接續研究的標的", symbols,
                                      index=symbols.index(selected_stock) if selected_stock in symbols else 0)
                st.button("接續至研究工作流", key="workbench_multi_symbol_continue",
                          on_click=_open_workflow_from_study, args=(owner, result, anchor))
