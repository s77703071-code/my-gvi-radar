"""Compare user-supplied hedge candidates with the same starting capital."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from .asset_state import build_asset_state
from .chart_quotes import load_chart_market_quote
from .foundation import AccountScope, failure_message, feature_enabled
from .hedge_evidence import HEDGE_HANDOFF_KEY, capture_hedge_study
from .hedge_study import HEDGE_RULE_VERSION, check_hedge_rules, study_grid_hedge, study_hedge
from .historical_risk import longest_contiguous, price_intervals
from .portfolio_research import _chart_symbol, format_twd
from .portfolio_risk import cash_budget
from .quote_contract import QuoteStatus
from .research_handoff import open_research_with_evidence
from .research_workflow import research_symbol


def aligned_path(primary, candidate):
    aligned = pd.concat((primary,candidate),axis=1,join="inner").sort_index()
    return longest_contiguous(aligned)


def _open_workflow_from_hedge(scope, evidence):
    open_research_with_evidence(st.session_state, HEDGE_HANDOFF_KEY, scope, evidence)


def _render_study_handoff(scope, state_key):
    saved = st.session_state.get(state_key)
    if not saved or not scope or saved[0] != scope or not saved[1]:
        return
    candidates = saved[1]
    with st.expander("避險研究證據"):
        symbol = st.selectbox("接續研究的避險標的", tuple(candidates), key=f"{state_key}_candidate")
        evidence = candidates[symbol]
        st.text(evidence.evidence)
        st.button("接續至研究工作流", key=f"{state_key}_handoff",
                  on_click=_open_workflow_from_hedge, args=(scope, evidence))


def render_hedge(read_ledger, *, grid=False, default_stock="", account=None):
    (st.subheader if grid else st.title)("網格與避險回測" if grid else "智慧避險")
    st.caption("依所選標的日線評估相關性及四級避險影響。使用者設定觸發與預留比例，結果限歷史研究。")
    form_key = "workbench_grid_hedge_research" if grid else "workbench_hedge_research"
    state_key = f"{form_key}_evidence"
    scope = AccountScope.from_session(account) if account and feature_enabled("GVI_HEDGE_WORKFLOW") else None
    with st.form(form_key):
        market, stock, candidates = st.columns((1,1,2))
        currency = market.selectbox("上市市場",("TWD","USD"),format_func={"TWD":"台股","USD":"美股"}.get,
                                    index=int(bool(default_stock) and not default_stock.endswith((".TW",".TWO"))))
        first = stock.text_input("主要標的",value=default_stock,max_chars=24)
        others = candidates.text_input("避險候選代號（最多五個，以逗號分隔）",max_chars=130)
        capital, reserve, costs = st.columns(3)
        total = capital.number_input("共同研究本金",min_value=0.0,value=None,step=100.0)
        budget = reserve.number_input("預留避險資金",min_value=0.0,value=None,step=100.0)
        trade_cost = costs.number_input("避險每次成交成本（%）",min_value=0.0,max_value=99.0,value=None,step=0.1)
        cols = st.columns(3)
        triggers = tuple(col.number_input(f"第 {level} 級回撤起點（%）",0.0,99.99,None,step=0.1)
                         for level,col in enumerate(cols,2))
        cols = st.columns(4)
        allocations = tuple(col.number_input(f"第 {level} 級預留資金使用率（%）",0.0,100.0,None,step=1.0)
                            for level,col in enumerate(cols,1))
        if grid:
            columns = st.columns(4)
            fees = tuple(col.number_input(label,0.0,5.0,None,step=0.01,format="%.4f")
                         for col,label in zip(columns[:3],("網格手續費（%）","網格賣出稅（%）","網格滑價（%）"),strict=True))
            levels = columns[3].number_input("網格格數",3,50,7,step=1)
        check_cash = st.checkbox("核對帳本現金保留額（台幣研究）")
        submitted = st.form_submit_button("比較避險候選")
    if not submitted:
        _render_study_handoff(scope, state_key)
        return
    if scope:
        st.session_state.pop(state_key, None)
    try:
        first = research_symbol(first)
        candidates = tuple(dict.fromkeys(research_symbol(item) for item in others.split(",") if item.strip()))
        if not 1 <= len(candidates) <= 5 or first in candidates or any(
            _chart_symbol({"asset_type":"股票","symbol":symbol,"currency":currency}) is None
            for symbol in (first,*candidates)
        ):
            raise ValueError("請輸入同上市市場的一個主要標的和一至五個不同的避險候選。")
        hedge_inputs = (triggers,allocations,total,budget,trade_cost)
        check_hedge_rules(*hedge_inputs)
        if grid and any(rate is None for rate in fees):
            raise ValueError("請填寫網格費用、賣出稅與滑價。")
        if check_cash and currency != "TWD":
            raise ValueError("帳本的現金保留額以台幣記錄。")
    except ValueError as error:
        st.warning(str(error))
        return
    budget_status = "本次未與真實帳本預算比對。"
    if check_cash:
        try:
            positions, settings, source = read_ledger()
            available = cash_budget(build_asset_state(positions),settings or {})
        except (ValueError, KeyError, RuntimeError) as error:
            budget_status = "帳本預算暫時無法取得。"
            st.warning(failure_message(error,"目前無法核對帳本現金。"))
        else:
            fit = available.covers(budget)
            st.write(f"{source}可用預算 {format_twd(available.available)}。")
            if fit is None:
                budget_status = "帳本資料不足，未判定預算。"
                st.warning("資料不足，無法判定避險資金是否在預算內。")
            elif not fit:
                budget_status = "避險預留資金超出帳本可用預算。"
                st.warning("預留資金超出帳本可用預算或低於現金保留額。")
            else:
                budget_status = "避險預留資金在帳本預算內。"
                st.info("預留避險資金在帳本的現金預算內。")
    zone = ZoneInfo("Asia/Taipei" if currency == "TWD" else "America/New_York")
    today = datetime.now(zone).date()
    history = {}
    first_prices = None
    for symbol in (first,*candidates):
        frame, quote = load_chart_market_quote(symbol,{"p":"1y","i":"1d","auto_adjust":True})
        history[symbol] = (price_intervals(frame,today),quote)
        if grid and symbol == first and frame is not None:
            first_prices = frame["Close"].copy()
            first_prices.index = pd.DatetimeIndex(first_prices.index.date)
    primary, source = history[first]
    if primary.empty:
        st.info(f"{first} 缺少可用日線。")
        return
    summary = []
    captured = {}
    for symbol in candidates:
        secondary, quote = history[symbol]
        pairs = aligned_path(primary,secondary)
        dates = f"{pairs.index[0][0]} 至 {pairs.index[-1][1]}" if len(pairs) else "—"
        row = {"候選":symbol,"區間":dates,"有效區間數":len(pairs),"來源":f"{source.source}／{quote.source}",
               "資料狀態":"沿用最後有效資料" if QuoteStatus.LAST_VALID in (source.status,quote.status) else "可取得"}
        if len(pairs) < (80 if grid else 20):
            row["資料狀態"] = "連續共同區間不足"
        elif grid:
            dates = pd.DatetimeIndex([pairs.index[0][0],*pairs.index.get_level_values("end")])
            equity_prices = first_prices.loc[dates]
            hedge_moves = pd.Series([0.0,*pairs.iloc[:,1]],index=dates)
            try:
                results, evidence = study_grid_hedge(
                    equity_prices,hedge_moves,hedge_inputs=hedge_inputs,grid_inputs=(*fees,levels),
                )
            except ValueError as error:
                summary.append({**row,"資料狀態":str(error)})
                continue
            rows = []
            for index,(label,path) in enumerate(zip(
                ("持有＋現金","持有＋避險","網格＋現金","網格＋避險"),results,strict=True
            )):
                primary_cost = evidence["grid_cost" if index >= 2 else "hold_cost"]
                rows.append({**row,"路徑":label,
                    "校準日期":f"{evidence['calibration_start']} 至 {evidence['calibration_end']}",
                    "評估日期":f"{evidence['evaluation_start']} 至 {evidence['evaluation_end']}",
                    "期末資產":float(path.equity[-1]),"期末資產／本金 %":float(path.equity[-1]/path.equity[0]*100),
                    "最大回撤 %":float(path.drawdown),"累計成交成本":primary_cost+float(path.costs)})
            summary.extend(rows)
            if scope:
                captured[symbol] = capture_hedge_study(first, symbol, pairs, rows, hedge_inputs, currency,
                                                       budget_status, grid_inputs=(*fees, levels),
                                                       grid_prices=equity_prices)
            continue
        else:
            unhedged, hedged = study_hedge(pairs.iloc[:,0],pairs.iloc[:,1],*hedge_inputs)
            row.update({"相關性":round(pairs.iloc[:,0].corr(pairs.iloc[:,1]),4) if (pairs.std() > 0).all() else None,
                "保留現金期末":float(unhedged.equity[-1]),"避險期末":float(hedged.equity[-1]),
                "保留現金最大回撤 %":float(unhedged.drawdown),"避險最大回撤 %":float(hedged.drawdown),
                "避險成交成本":float(hedged.costs),"避險成交金額":float(hedged.turnover)})
            if scope:
                captured[symbol] = capture_hedge_study(first, symbol, pairs, [row], hedge_inputs, currency, budget_status)
        summary.append(row)
    st.dataframe(summary,hide_index=True)
    st.caption(f"規則版本 {HEDGE_RULE_VERSION} · {currency}。各路徑保留同額避險資金，"
               "以前一個收盤已知的回撤於下一收盤調整避險部位。")
    if grid:
        st.caption("以原雙邊網格的校準與回測邏輯計算。網格與持有路徑使用同一費率並估列平倉費用。"
                   "避險部位以期末市值納入，累計成交成本不含未實際成交的期末費用。")
    else:
        st.caption("期末按市值估算。成本只計變動的避險部位，未含期末賣出。")
    if scope and captured:
        st.session_state[state_key] = (scope, captured)
        _render_study_handoff(scope, state_key)
