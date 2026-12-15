"""Operate the isolated hedge-grid comparison from the grid workspace."""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
from hashlib import sha256

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .chart_view import daily_candlestick, render_chart_workspace
from .fixed_grid_study import GridPlan
from .foundation import AccountScope, failure_message, feature_enabled
from .grid_market_regime import GRID_MARKET_RULE_VERSION, MARKET_DECISION_REASONS, GridMarketPolicy, classify_grid_market
from .hedge_grid_ai_view import render_hedge_grid_ai
from .hedge_grid_comparison import (
    GridComparison, GridPortfolioAllocation, RISK_WINDOW, compare_hedge_grid, comparison_metrics, hedge_risk_history,
    historical_grid_regimes, historical_grid_stress, unhedged_grid_reference,
)
from .hedge_grid_equity_chart import render_hedge_grid_equity_chart
from .hedge_grid_evidence import (
    HedgeGridEvidence, capture_hedge_grid, extend_hedge_grid_archive, price_only_display, verify_hedge_grid_archive,
)
from .hedge_grid_history import (
    EXCHANGE_PRICE_SOURCES, HedgeGridHistory, HedgeGridHistoryUnavailable,
    grid_price_source, read_hedge_grid_history,
)
from .hedge_grid_portfolio import GridPortfolioContext, grid_portfolio_context
from .hedge_grid_study import HEDGE_GRID_MODES, HEDGE_GRID_VERSION, MODE_NAMES, STRATEGIES, HedgeGridPlan, grid_funding_rules
from .hedge_grid_trade_log import render_grid_fill_log
from .radar_daily import radar_reference
from .research_handoff import HEDGE_HANDOFF_KEY, open_research_with_evidence
from .research_strategy_evidence import json_bytes


STATE_KEY = "workbench_hedge_grid_result"
REGIMES = {"uptrend":"上漲趨勢", "downtrend":"下跌趨勢", "range":"區間震盪", "transition":"趨勢轉換",
           "high_volatility":"高波動行情", "extreme":"極端行情", "undetermined":"無法有效辨識"}
STATUSES = {"eligible_for_research":"可進行網格研究", "grid_unsuitable":"不適合網格",
            "insufficient_evidence":"證據不足"}
HEDGE_DECISIONS = {"waiting_first_close":"等待首日收盤", "configured":"依設定",
                   "insufficient_evidence":"證據不足", "hedge_unsuitable":"不適合對沖",
                   "evidence_available":"已取得可用證據"}


@dataclass(frozen=True)
class SavedHedgeComparison:
    scope_key: tuple[AccountScope, str, str]
    request: tuple
    history: HedgeGridHistory
    result: GridComparison
    market: pd.DataFrame
    portfolio: GridPortfolioContext | None
    evidence: HedgeGridEvidence | None
    display: dict
    source_error: str | None = None


@dataclass(frozen=True)
class SavedHedgeFollowUp:
    identity: tuple[AccountScope, str, str]
    requested_end: date
    result: GridComparison
    evidence: HedgeGridEvidence
    source_error: str | None = None


def _weights(raw):
    weights = {}
    try:
        for line in raw.splitlines():
            if not line.strip():
                continue
            name, number = line.split("=", 1)
            symbol = radar_reference(name)[0]
            value = Decimal(number.strip()) / 100
            if symbol in weights or not value.is_finite() or value <= 0:
                raise ValueError
            weights[symbol] = value
        if not weights or len(weights) > 8 or sum(weights.values()) > 1:
            raise ValueError
    except (ValueError, ArithmeticError) as error:
        raise ValueError("請每行輸入「標的=百分比」，最多八檔且總比重不得超過 100%。") from error
    return weights


DEFAULT_GRID_COSTS = (0.1425, 0.3, 0.05)
DEFAULT_RISK_TRIGGERS = (5.0, 10.0, 15.0)
DEFAULT_RISK_ALLOCATIONS = (10.0, 25.0, 40.0, 50.0)
DEFAULT_FIXED_FRACTION = 25.0


class _HedgeDraft:
    """Keep private draft values outside Streamlit's navigation-cleaned widget keys."""

    def __init__(self, scope, selected_stock):
        state = st.session_state
        owner_key = "workbench_hedge_grid_draft_owner"
        if state.get(owner_key) != scope:
            for key in list(state):
                if key.startswith(("workbench_hedge_grid_", "hedge_grid_performance_")) or key == HEDGE_HANDOFF_KEY:
                    state.pop(key, None)
            state[owner_key] = scope
        self.values = state.setdefault("workbench_hedge_grid_draft", {}).setdefault(selected_stock, {})
        identity = sha256(repr((scope, selected_stock)).encode()).hexdigest()[:20]
        self.prefix = f"workbench_hedge_grid_widget_{identity}:"

    def widget(self, container, method, label, *args, **kwargs):
        key = self.prefix + label
        selected = self.values.get(label)
        if method == "selectbox" and selected not in args[0]:
            self.values.pop(label, None)
            if key in st.session_state and st.session_state[key] not in args[0]:
                st.session_state.pop(key)
        if label in self.values:
            if method == "selectbox":
                kwargs["index"] = args[0].index(selected)
            elif method == "multiselect":
                kwargs["default"] = selected
            elif method == "number_input" and len(args) >= 3:
                args = (*args[:2], selected, *args[3:])
            elif method == "date_input" and args:
                args = (selected, *args[1:])
            else:
                kwargs["value"] = selected
        value = getattr(container, method)(label, *args, key=key, **kwargs)
        self.values[label] = list(value) if isinstance(value, list) else value
        return value


def _hedge_form(primary, mode, can_read_ledger, scope):
    draft = _HedgeDraft(scope, primary)
    primary = primary or "2603.TW"
    reference, market, *_ = radar_reference(primary)
    zone = "Asia/Taipei" if market == "XTAI" else "America/New_York"
    yesterday = datetime.now(ZoneInfo(zone)).date() - timedelta(days=1)
    examples = ("00632R.TW", "00664R.TW") if market == "XTAI" else ("SH",)
    examples = tuple(symbol for symbol in examples if symbol != reference)
    st.caption("以下為研究示例，不是交易建議。可先用預填參數執行，或輸入同市場避險標的。")
    first, second, start_col, end_col = st.columns(4)
    stock = draft.widget(first, "text_input", "主要標的", value=primary, max_chars=24)
    suggested = draft.widget(second, "selectbox", "避險標的示例", examples)
    start = draft.widget(start_col, "date_input", "區間起日", yesterday - timedelta(days=185), max_value=yesterday)
    end = draft.widget(end_col, "date_input", "區間迄日", yesterday, max_value=yesterday)
    hedge = (draft.widget(st, "text_input", "自訂避險標的（選填，優先於示例）", max_chars=24).strip() or suggested)
    st.caption("反向 ETF 通常追蹤單日反向報酬；每日重置、波動與費用會造成累積偏離，"
               "不保證長期或個股對沖有效。")
    weights = None
    if mode == "portfolio":
        share = draft.widget(st, "number_input", "網格占非避險資金的比重（%）",0.1,99.9,50.0,step=1.0)
        example_allocation = "0050.TW=60" if market == "XTAI" else "SPY=60"
        basket = draft.widget(st, "text_area", "其餘資金的歷史配置，逐行填寫",
                              value=example_allocation,
                              help="預設為示例，未配置的比重以現金持有。真實研究請填寫起始當時可取得的配置。",
                              max_chars=400)
        weights = (basket,share)
    first, second, third, fourth = st.columns(4)
    total = draft.widget(first, "number_input", "共同研究本金", min_value=0.0, value=100000.0, step=1000.0)
    reserve = draft.widget(second, "number_input", "預留避險資金", min_value=0.0, value=20000.0, step=1000.0)
    hedge_cost = draft.widget(third, "number_input", "避險單邊成本（%）", 0.0, 5.0, 0.1425, step=0.01, format="%.4f")
    base_budget = draft.widget(st, "number_input", "主要策略資金（固定比較基準）", min_value=0.01,
                                  value=70000.0, step=1000.0,
                                  help="本金扣除主要策略資金與避險預留後為保留現金。"
                                       "只改避險預留時，未對沖策略保有相同的主要資金與總本金。")
    if mode == "portfolio":
        st.caption("組合線的主要策略資金由網格與組合持有共同分配。")
    fixed = (draft.widget(fourth, "number_input", "固定使用預留資金（%）", 0.0, 100.0, DEFAULT_FIXED_FRACTION, step=1.0)
             if mode == "fixed" else DEFAULT_FIXED_FRACTION)
    check_ledger = can_read_ledger and draft.widget(st, "checkbox", "比對目前台幣投資組合的資金預算與風險")
    performance_archive = None
    if can_read_ledger and feature_enabled("GVI_PORTFOLIO_ADJUSTED_PERFORMANCE"):
        performance_archive = st.file_uploader("投資組合的入出金績效證據（選用）", type=["json"],
            key=f"hedge_grid_performance_{scope.local_id}_{scope.cloud_id or 'local'}",
            help="上傳後會使用同一帳本的全部快照比對調整後回撤及現行門檻。請從投資組合的風險頁匯出。")
    with st.expander("網格、四級避險與市場判定設定"):
        row = st.columns(4)
        defaults = DEFAULT_GRID_COSTS if market == "XTAI" else (0.0,0.0,0.05)
        costs = tuple(draft.widget(field, "number_input", label,0.0,5.0,default,step=0.01,format="%.4f")
                      for field,label,default in zip(
                          row[:3],("手續費（%）","賣出稅（%）","滑價（%）"),defaults,strict=True))
        levels = draft.widget(row[3], "number_input", "雙策略格數",3,50,7)
        st.caption("固定價位網格以 60 筆校準期決定區間與格數，比較採 50% 初始持股與固定股數。")
        triggers, allocations = DEFAULT_RISK_TRIGGERS, DEFAULT_RISK_ALLOCATIONS
        if mode == "dynamic":
            triggers = tuple(draft.widget(col, "number_input", f"第 {i} 級回撤起點（%）",0.0,99.99,default,step=0.1)
                             for i,(col,default) in enumerate(zip(st.columns(3),triggers,strict=True),2))
            allocations = tuple(draft.widget(col, "number_input", f"第 {i} 級預留使用率（%）",0.0,100.0,default,step=1.0)
                                for i,(col,default) in enumerate(zip(st.columns(4),allocations,strict=True),1))
        else:
            st.caption("四級對照線固定用範例：回撤門檻 5／10／15%，預留使用率 10／25／40／50%。")
        if mode != "fixed":
            st.caption("固定比例對照線使用範例：動用預留資金的 25%。")
        stat1, stat2 = st.columns(2)
        lookback = draft.widget(stat1, "number_input", "避險證據觀察日",20,252,60)
        inverse_min = draft.widget(stat2, "number_input", "最低反向相關強度",0.0,1.0,0.3,step=0.05)
        if mode in ("fixed","dynamic"):
            st.caption("相關性設定供風險巡檢，仍依固定比例或四級規則決定部位。")
        window1, window2, move1, move2 = st.columns(4)
        short = draft.widget(window1, "number_input", "短期觀察日",5,251,10)
        long = draft.widget(window2, "number_input", "長期觀察日",6,252,60)
        short_move = draft.widget(move1, "number_input", "短期方向門檻（%）",0.01,100.0,2.0)
        long_move = draft.widget(move2, "number_input", "長期方向門檻（%）",0.01,100.0,5.0)
        vol1, vol2, daily = st.columns(3)
        high = draft.widget(vol1, "number_input", "高波動年化門檻（%）",0.01,999.0,25.0)
        extreme = draft.widget(vol2, "number_input", "極端波動年化門檻（%）",0.01,999.0,60.0)
        shock = draft.widget(daily, "number_input", "極端單日變動門檻（%）",0.01,99.99,7.0)
        eligible = draft.widget(st, "multiselect", "允許進一步研究的市場狀態", tuple(REGIMES)[:-1],
                                  default=["range"], format_func=REGIMES.get,
                                  help="用於判斷樣本期末是否允許交接，不會刪除非選定交易日；"
                                       "不符合時僅顯示歷史觀察。")
    price_only = draft.widget(st, "checkbox", "略過公司事件，僅做價格試算（不計股息、拆股及其他分配）",
                             help="只供試算。日線仍須對齊；不會輸出正式研究快照、AI 解讀或交接。")
    submitted = st.button("執行樣本外比較")
    hedge_plan = HedgeGridPlan(mode,total,reserve,hedge_cost,triggers,allocations,fixed,lookback,inverse_min,base_budget)
    market_policy = GridMarketPolicy(short,long,short_move,long_move,high,extreme,shock,frozenset(eligible))
    return (submitted, stock, hedge, start, end, hedge_plan, market_policy, (levels,costs), weights,
            check_ledger, performance_archive, price_only)


def _render_grid_portfolio(context):
    with st.expander("目前投資組合與預留預算"):
        label = "帳本估算市值" if context.complete else "可估值小計"
        _portfolio_money(label, context.total_value)
        _portfolio_money("保留現金後可用預算", context.cash_available)
        if context.invested_share is not None:
            st.write(f"非現金曝險 {_percent(context.invested_share):.2f}%")
        else:
            st.caption("現金或估值資料不足，暫無法核對非現金曝險與配置偏離。")
        if context.concentration is not None:
            st.write(f"最大單一持倉占比 {_percent(context.concentration):.2f}%")
        if context.allocation_deviations:
            rows = [{"類別":name, "占比（%）":float(actual), "目標（%）":float(target),
                     "偏離（百分點）":float(gap), "達帳本提醒門檻":reached}
                    for name,actual,target,gap,reached in context.allocation_deviations]
            included = {row["類別"] for row in rows}
            rows.extend({"類別":name, "占比（%）":_percent(value)} for name,value in context.allocations
                        if name not in included)
            st.dataframe(rows, hide_index=True)
        elif context.allocations:
            st.dataframe([{"類別":name, "占比（%）":_percent(value)} for name,value in context.allocations],
                         hide_index=True)
        if context.last_snapshot_value is not None:
            _portfolio_money("最近快照總資產", context.last_snapshot_value)
        if context.latest_drawdown is not None:
            label = "入出金調整後回撤" if context.cash_adjusted else "最近快照回撤"
            basis = ("已核對全部快照與本次提供的入出金，採帳本現行門檻"
                     if context.cash_adjusted else "未校正期間入出金")
            st.write(f"{label} {context.latest_drawdown:.2f}% · 最大回撤 {context.maximum_drawdown:.2f}%")
            st.caption(f"{context.drawdown_level or '尚無已存門檻'} · {context.last_snapshot} · {basis}")
        else:
            st.caption("目前缺少足以核對回撤的歷史快照。")
            if context.last_snapshot:
                st.caption(f"最近快照 · {context.last_snapshot}")
        st.caption(f"{context.source} · 核對於 {context.checked_at} 台北時間。依帳本已存數量、價格與匯率估算，"
                   "資料僅供本次預算檢查。")


def _portfolio_money(label, amount):
    st.write(f"{label} · " + ("資料不足" if amount is None else f"NT$ {amount:,.2f}"))


def _render_hedge_risk(result, currency, *, mode, market_symbol, key="workbench_hedge_grid_risk_strategy"):
    paths = {path.strategy: path for path in result.paths}
    choices = [strategy for strategy, path in paths.items() if path.hedge_marks]
    strategy = st.selectbox("對沖風險紀錄", choices, format_func=STRATEGIES.get,
                            index=choices.index(f"hedge_{mode}"), key=key)
    reference = unhedged_grid_reference(strategy)
    unhedged = comparison_metrics(result, paths[reference])
    hedged = comparison_metrics(result, paths[strategy])
    st.markdown("**同組避險效果**")
    st.caption(f"以{STRATEGIES[reference]}為基準。下列差異為對沖後減去未對沖。")
    nav_before, nav_after = (metrics["ending_equity"] for metrics in (unhedged, hedged))
    drawdown_before, drawdown_after = (metrics["max_drawdown"] * 100 for metrics in (unhedged, hedged))
    cost_before, cost_after = (metrics["transaction_costs"] for metrics in (unhedged, hedged))
    st.dataframe([
        {"項目": f"期末淨值（{currency}）", "未對沖": f"{nav_before:,.2f}", "對沖後": f"{nav_after:,.2f}",
         "對沖差異": f"{nav_after - nav_before:+,.2f}"},
        {"項目": "最大回撤", "未對沖": f"{drawdown_before:.2f}%", "對沖後": f"{drawdown_after:.2f}%",
         "對沖差異": f"{drawdown_after - drawdown_before:+.2f} 個百分點"},
        {"項目": f"成交成本（{currency}）", "未對沖": f"{cost_before:,.2f}", "對沖後": f"{cost_after:,.2f}",
         "對沖差異": f"{cost_after - cost_before:+,.2f}"},
    ], hide_index=True, width="stretch")
    risk = hedge_risk_history(result,strategy)
    labels = {"hedged_drawdown":"對沖回撤（%）","unhedged_drawdown":"同組未對沖回撤（%）"}
    st.line_chart(risk[list(labels)].mul(100).rename(columns=labels))
    st.caption(f"樣本外每日收盤風險。回撤從各路徑高點計算，日波動採最近 {RISK_WINDOW} 個交易日，"
               "資料不足顯示空白。決策資料日以實際回測紀錄為準。")
    rows = risk.tail(RISK_WINDOW).sort_index(ascending=False)
    marks = paths[strategy].hedge_marks[-len(rows):][::-1]
    table = pd.DataFrame({
        "收盤日": rows.index.date,
        "決策資料日": rows["decision_as_of"].dt.date,
        "決策依據": rows["status"].map(HEDGE_DECISIONS),
        "回撤級別": pd.array([mark.level + 1 if mark.level is not None else None for mark in marks], dtype="Int64"),
        "對沖部位（%）": rows["hedge_share"] * 100,
        "對沖日波動（%）": rows["hedged_volatility"] * 100,
        "未對沖日波動（%）": rows["unhedged_volatility"] * 100,
        "決策時相關性": rows["correlation"].where(rows["decision_as_of"].notna()),
        "扣成本後淨值差": rows["nav_difference"],
    })
    if strategy == "hedge_market_beta":
        table["主要標的 Beta"] = [mark.primary_beta if mark.decision_as_of is not None else None for mark in marks]
        table["避險標的 Beta"] = [mark.hedge_beta if mark.decision_as_of is not None else None for mark in marks]
        st.caption(f"Beta 以 {market_symbol} 為市場基準，沿用決策資料日可取得的估計值。")
    st.dataframe(table, hide_index=True, width="stretch")


def _hedge_grid_candles(bars, symbol, path, verified_exchange_gaps):
    figure = go.Figure(daily_candlestick(bars,symbol))
    trades = [fill for fill in path.fills if fill.symbol == symbol and fill.session in bars.index]
    for buy, label, marker, color in ((True,"模擬買進","triangle-up","#177957"),
                                      (False,"模擬賣出","triangle-down","#d14a42")):
        selected = [fill for fill in trades if (fill.quantity > 0) == buy]
        if selected:
            figure.add_scatter(
                x=[fill.session for fill in selected],y=[float(fill.price) for fill in selected],
                text=[f"{abs(fill.quantity):,.4f} 股 · {grid_price_source(symbol, fill.session, verified_exchange_gaps)}"
                      for fill in selected],name=label,mode="markers",
                marker={"symbol":marker,"size":10,"color":color,"line":{"color":"white","width":1}},
                hovertemplate="%{x|%Y-%m-%d} · %{y:.2f} · %{text}<extra>%{fullData.name}</extra>",
            )
    figure.update_xaxes(type="date",rangeslider_visible=False,hoverformat="%Y-%m-%d",
                        spikemode="across",spikesnap="cursor")
    figure.update_yaxes(side="right",spikemode="across",spikesnap="cursor")
    figure.update_layout(height=435,template="plotly_white",margin=dict(l=12,r=14,t=28,b=34),
                         legend=dict(orientation="h",y=1.12),dragmode="pan",
                         newshape=dict(line=dict(color="#d04d38",width=2)))
    return figure


def _render_hedge_grid_chart(scope, history, result, archive):
    if not st.toggle("查看 K 線與模擬成交標註",key="workbench_hedge_grid_chart_open"):
        return
    symbol = st.selectbox("標註標的",tuple(history.histories),key="workbench_hedge_grid_chart_symbol")
    strategies = {path.strategy:path for path in result.paths}
    strategy = st.selectbox("成交策略",tuple(strategies),format_func=STRATEGIES.get,key="workbench_hedge_grid_chart_strategy")
    bars = history.histories[symbol].loc[result.sessions]
    st.caption(f"{history.currency} · 樣本外歷史日線 · {history.source}。"
               "標註使用本次模擬成交日與價格，交易成本請查逐筆日誌。")
    render_chart_workspace(_hedge_grid_candles(bars,symbol,strategies[strategy],history.exchange_price_days),scope,
                           f"hedge-grid:{archive['input_digest']}:{symbol}", f"{symbol} 對沖網格研究 K 線")


def _render_historical_stress(result, benchmark, market_symbol, record):
    threshold = record["threshold_pct"]
    st.markdown("**樣本外實際市場急漲急跌**")
    st.caption(f"{market_symbol} 單日收盤漲跌幅絕對值達 {Decimal(threshold):f}% 的全部交易日。"
               "沿用各策略當日完成的模擬淨值和成本。首日以共同本金計算。"
               "極端日認定於當日收盤後完成，僅用於回顧。")
    days = historical_grid_stress(result, benchmark, threshold)
    if not days:
        st.info(f"本次 {record['evaluated_sessions']} 個樣本外交易日沒有達到門檻，極端行情證據不足。")
        return
    st.caption(f"共核對 {record['evaluated_sessions']} 日，急漲 {record['up_sessions']} 日，急跌 {record['down_sessions']} 日。")
    st.dataframe([
        {"交易日": row["date"], "市場漲跌（%）": float(row["benchmark_pct"]),
         **{STRATEGIES[strategy]: float(value) for strategy, value in row["strategy_pct"].items()}}
        for row in days
    ], hide_index=True, width="stretch", column_config={
        STRATEGIES[path.strategy]: st.column_config.NumberColumn(f"{STRATEGIES[path.strategy]} 淨值變動（%）", format="%.2f")
        for path in result.paths
    })


def _render_position_stress(rows):
    if rows and "shocks_pct" not in rows[0]:
        st.caption("舊版情境將主標的與組合持倉一併下調 20%，避險部位分別上漲或下跌 15%。")
        st.dataframe([{"情境":row["scenario"], "策略":STRATEGIES[row["strategy"]],
                       "情境淨值":float(row["equity"]), "淨值變動（%）":float(row["change_pct"])}
                      for row in rows], hide_index=True, width="stretch")
        return
    st.caption("以期末持倉套用價格變動，現金維持原額，期間沒有新成交。同一標的在各部位採用相同變動。")
    st.dataframe([
        {"情境":row["scenario"], "策略":STRATEGIES[row["strategy"]],
         "主標的假設（%）":float(row["shocks_pct"]["primary"]),
         "其他持倉假設（%）":float(row["shocks_pct"]["basket"]),
         "避險標的假設（%）":float(row["shocks_pct"]["hedge"]),
         "主標的損益":float(row["primary_change"]), "其他持倉損益":float(row["basket_change"]),
         "避險標的損益":float(row["hedge_change"]), "情境淨值":float(row["equity"]),
         "淨值變動（%）":float(row["change_pct"])}
        for row in rows
    ], hide_index=True, width="stretch")


def _render_market_decision(archive):
    record = archive["result"].get("market_decision_evidence")
    if not record:
        return
    through = record["observed_through"] or "無可核對的前一日"
    st.caption(f"判定交易日 {record['session']} · 所用市場收盤資料截至 {through}。"
               f"{MARKET_DECISION_REASONS[record['reason']]}")
    policy = archive["input"]["market_policy"]
    numbers = record["latest"]
    if numbers["short_move_pct"] is not None:
        found = {name:float.fromhex(value) for name,value in numbers.items()}
        st.caption(f"{policy['short_window']} 日漲跌 {found['short_move_pct']:+.2f}% · "
                   f"{policy['long_window']} 日漲跌 {found['long_move_pct']:+.2f}% · "
                   f"短期年化波動 {found['annual_volatility_pct']:.2f}% · "
                   f"最近單日漲跌 {found['latest_move_pct']:+.2f}%。")
    st.caption("樣本外判定日數 · " + " · ".join(f"{STATUSES[status]} {count} 日"
                                          for status,count in record["coverage"].items()))


def _render_market_scope(record):
    allowed = record["market_status"] == "eligible_for_research"
    regime = REGIMES[record["market_regime"]]
    evidence = record.get("market_decision_evidence", {})
    session = evidence.get("session") or record["holdout"][1]
    if not allowed:
        reason = MARKET_DECISION_REASONS.get(evidence.get("reason"),STATUSES[record["market_status"]])
        st.warning(f"僅供歷史觀察｜{session} 的市場狀態為「{regime}」。{reason}"
                   "不提供快照、研究交接或 AI 解讀。")
    return allowed


def _exact_terminal(value):
    return "未提供" if value is None else format(value,"f")


def _results(history, result, market, portfolio, archive, *, run_revision=0):
    _render_market_scope(archive["result"])
    counts = market.loc[result.sessions, "status"].value_counts()
    outside = int(counts.get("grid_unsuitable",0))
    unknown = int(counts.get("insufficient_evidence",0))
    if outside or unknown:
        st.caption(f"樣本外有 {outside} 日超出所選狀態、{unknown} 日證據不足。"
                   "比較仍保留完整時間序列，不是只用所選狀態日算出的績效。")
    if portfolio:
        _render_grid_portfolio(portfolio)
    chart_dates = result.sessions.insert(0, result.calibration_end)
    chart = pd.DataFrame({
        STRATEGIES[path.strategy]: [float(value) for value in (result.initial_capital, *path.equity)]
        for path in result.paths
    }, index=chart_dates)
    render_hedge_grid_equity_chart(chart,history.currency,run_revision=run_revision)
    rows = []
    for path in result.paths:
        m = comparison_metrics(result,path)
        funding = {}
        if result.primary_budget is not None:
            active_reserve = result.hedge_budget if path.hedge_marks else 0
            funding = {
                "主要策略資金":float(result.primary_budget),
                "避險預留":float(active_reserve),
                "起始保留現金":float(result.initial_capital - result.primary_budget - active_reserve),
            }
        basket = "、".join(f"{symbol}: {_exact_terminal(quantity)}" for symbol,quantity in path.ending_basket_shares)
        rows.append({"策略":STRATEGIES[path.strategy], **funding, "期末淨值":float(m["ending_equity"]),
                     "期末現金":_exact_terminal(path.ending_cash),
                     "期末主標的股數":_exact_terminal(path.ending_main_shares),
                     "期末避險標的股數":_exact_terminal(path.ending_hedge_shares),
                     "期末組合持有股數":basket or "不適用", "模擬成交次數":len(path.fills),
                     "累積報酬（%）":m["cumulative_return"]*100, "年化報酬（%）":_percent(m["annualized_return"]),
                     "最大回撤（%）":m["max_drawdown"]*100, "夏普":m["sharpe"], "索提諾":m["sortino"], "卡瑪":m["calmar"],
                     "資金使用率（%）":m["capital_utilization"]*100, "已實現損益":float(m["realized_pnl"]),
                     "庫存未實現損益":float(m["inventory_pnl"]), "避險損益":float(m["hedge_pnl"]),
                     "交易成本":float(m["transaction_costs"]), "現金分配權益":
                     "未納入" if history.price_only else float(m["distribution_income"])})
    st.markdown("**策略摘要**")
    for row in rows:
        st.markdown(f"**{row['策略']}**")
        st.write(f"淨值 {row['期末淨值']:,.2f} {history.currency} · "
                 f"報酬 {row['累積報酬（%）']:+.2f}% · 回撤 {row['最大回撤（%）']:.2f}%")
    with st.expander("期末庫存、現金與完整比較表"):
        chosen = st.selectbox("查看單一策略",tuple(range(len(rows))),format_func=lambda i: rows[i]["策略"],
                              key="workbench_hedge_grid_summary_strategy")
        item = rows[chosen]
        st.write(f"期末現金：{item['期末現金']} {history.currency}｜模擬成交：{item['模擬成交次數']} 筆")
        st.write(f"{history.primary} 主策略股數：{item['期末主標的股數']}｜"
                 f"{history.hedge} 避險部位股數：{item['期末避險標的股數']}")
        if item["期末組合持有股數"] != "不適用":
            st.write("獨立組合持倉：",item["期末組合持有股數"])
        st.caption("股數、現金取自模擬帳本收盤餘額，現金不含應收股息。成交含首次建倉及各部位已成交的模擬訂單。")
        st.dataframe(rows, hide_index=True, width="stretch")
    st.caption(f"{history.currency} · 校準 {result.calibration_start:%Y-%m-%d} 至 {result.calibration_end:%Y-%m-%d} · "
               f"樣本外 {result.sessions[0]:%Y-%m-%d} 至 {result.sessions[-1]:%Y-%m-%d} · "
               f"{result.traditional_plan.count} 格傳統網格 · {result.dual_levels[2]} 格雙策略。")
    st.caption("淨值曲線首點為樣本外開始前的共同本金。各交易日使用收盤估值並扣除已發生的模擬成交成本。"
               + ("本次未納入公司事件。" if history.price_only else "現金分配權益按前一日持有量認列。")
               + "年化期間自共同本金所屬收盤日至期末。夏普與索提諾採 0% 基準，樣本未滿半年時不顯示年化比率。")
    latest = market.iloc[-1]
    st.write(f"{history.market_symbol} · {REGIMES[latest.regime]} · {STATUSES[latest.status]}")
    st.caption("此結果用於比較所選樣本。對沖策略的普遍優勢仍須更多獨立驗證。")
    with st.expander("市場環境、壓力情境與避險風險"):
        _render_market_decision(archive)
        _render_hedge_risk(result, history.currency, mode=archive["input"]["hedge_plan"]["mode"],
                           market_symbol=history.market_symbol)
        _render_position_stress(archive["result"]["stress"])
        if observed := archive["result"].get("historical_stress"):
            _render_historical_stress(result, history.market, history.market_symbol, observed)
        evidence = historical_grid_regimes(result, market)
        st.dataframe([{"策略":STRATEGIES[row["strategy"]], "市場環境":REGIMES[row["regime"]],
                       "區間日數":row["sessions"], "平均單日報酬（%）":_percent(row["mean_return"]),
                       "最差單日報酬（%）":_percent(row["worst_return"])}
                      for row in evidence], hide_index=True, width="stretch")
    with st.expander("資料來源與驗證版本"):
        st.caption(f"{history.source} · {history.exchange_reference} · 查核 {history.observed_at}。")
        if any(symbol.endswith(".TWO") for symbol in history.histories):
            st.caption("上櫃標的已比對櫃買指數與個股成交報表的交易日。")
        for symbol, days in history.exchange_price_days.items():
            source = EXCHANGE_PRICE_SOURCES[symbol.rsplit(".", 1)[-1]]
            st.caption(f"{symbol} 日線補入來源為{source}。日期 {'、'.join(days)}。")
        st.caption(f"對沖 {HEDGE_GRID_VERSION} · 市場辨識 {GRID_MARKET_RULE_VERSION} · 比較 {result.version}。")
        st.json(history.digests)


def _percent(value):
    return None if value is None else value * 100


def render_hedge_grid_follow_up(account, archive, run_id):
    try:
        inputs = archive["input"]
        start, through = map(date.fromisoformat,(inputs["dates"][0],inputs["dates"][-1]))
        exchange = {"XTAI":"Asia/Taipei","XNYS":"America/New_York"}[inputs["exchange"]]
    except (KeyError,TypeError,ValueError,IndexError):
        return
    latest = min(start + timedelta(days=1850),datetime.now(ZoneInfo(exchange)).date())
    if latest <= through:
        return
    key = f"workbench_grid_follow_up_{run_id}"
    scope = AccountScope.from_session(account)
    identity = (scope,run_id,archive["input_digest"])
    state_key = "workbench_grid_risk_follow_up"
    saved = st.session_state.get(state_key)
    if saved is not None and (not isinstance(saved,SavedHedgeFollowUp) or saved.identity != identity):
        st.session_state.pop(state_key,None)
        saved = None
    with st.form(key):
        end = st.date_input("續查至",latest,min_value=through+timedelta(days=1),max_value=latest,key=f"{key}_date")
        check = st.form_submit_button("續查已收盤的對沖風險")
    if check:
        st.session_state.pop(state_key,None)
        previous = saved
        saved = None
        try:
            result, evidence = extend_hedge_grid_archive(archive,inputs["primary"],end,STRATEGIES,
                                                        read_history=read_hedge_grid_history)
        except HedgeGridHistoryUnavailable as error:
            if previous is not None and previous.requested_end == end:
                saved = replace(previous,source_error=str(error))
            else:
                st.warning(str(error))
        except ValueError as error:
            st.warning(str(error))
        except (KeyError,TypeError,RuntimeError,ArithmeticError) as error:
            st.warning(failure_message(error,"目前無法續查，原快照已保留。"))
        else:
            saved = SavedHedgeFollowUp(identity,end,result,evidence)
        if saved is not None:
            st.session_state[state_key] = saved
    if saved:
        result, evidence = saved.result, saved.evidence
        preceding = evidence.archive["input"]["preceding"]
        parent = preceding["last_session"]
        latest_day = evidence.archive["input"]["dates"][-1]
        allowed = _render_market_scope(evidence.archive["result"])
        if saved.source_error:
            st.warning(f"{saved.source_error} 顯示同日期上次取得的續查結果，結果截至 {latest_day}。")
        elif allowed:
            st.success(f"已在原研究的 {parent} 之後核對新收盤資料，續查至 {latest_day}。")
        if revisions := preceding["adjusted_close_revision_days"]:
            details = "、".join(f"{symbol} {days} 日" for symbol,days in revisions.items())
            st.caption(f"行情來源的歷史還原價修訂共 {details}。續查比對通過原始收盤、公司事件及逐筆模擬成交。")
        inputs = evidence.archive["input"]
        _render_hedge_risk(result, inputs["currency"], mode=inputs["hedge_plan"]["mode"],
                           market_symbol=inputs["market_symbol"], key=f"{key}_risk")
        with st.expander("期末持倉壓力情境"):
            _render_position_stress(evidence.archive["result"]["stress"])
        with st.expander("續查的市場判定"):
            _render_market_decision(evidence.archive)
        if observed := evidence.archive["result"].get("historical_stress"):
            benchmark = pd.Series([float.fromhex(value) for value in inputs["market_close"]],
                                  index=pd.DatetimeIndex(inputs["dates"]))
            with st.expander("歷史壓力紀錄"):
                _render_historical_stress(result, benchmark, inputs["market_symbol"], observed)
        if not allowed:
            return
        if st.toggle("查看續查期間的模擬成交", key=f"{key}_fills_open"):
            render_grid_fill_log(result, STRATEGIES, inputs, key=f"{key}_fills", after=parent,
                                 default_strategy=f"hedge_{inputs['hedge_plan']['mode']}")
        st.download_button("下載續查快照 JSON",json_bytes(evidence.archive),
                           file_name=f"hedge-grid-{evidence.archive['input_digest'][:12]}.json",
                           mime="application/json",key=f"{key}_download")
        if not saved.source_error:
            st.button("將續查交給研究工作流",key=f"{key}_handoff",
                      on_click=open_research_with_evidence,
                      args=(st.session_state,HEDGE_HANDOFF_KEY,scope,evidence))


def render_hedge_grid(account, selected_stock, *, read_ledger=None):
    st.subheader("對沖網格研究")
    st.caption("歷史研究與虛擬資金試算。由完整淨值、成本和風險證據比較所選標的。")
    scope = AccountScope.from_session(account)
    draft = _HedgeDraft(scope, selected_stock)
    mode = draft.widget(st, "selectbox", "對沖研究模式", HEDGE_GRID_MODES, format_func=MODE_NAMES.get)
    (submitted, stock, hedge, start, end, hedge_plan, market_policy, grid, weights,
     check_ledger, performance_archive, price_only) = _hedge_form(selected_stock, mode, read_ledger is not None, scope)
    saved = st.session_state.get(STATE_KEY)
    scope_key = (scope, selected_stock, mode)
    if saved is not None and (not isinstance(saved,SavedHedgeComparison) or saved.scope_key != scope_key):
        st.session_state.pop(STATE_KEY)
        saved = None
    # A private upload is deliberately not persisted with the draft. If it is
    # missing or replaced, the priced result may not stand for the new request.
    archive_digest = (sha256(performance_archive.getvalue()).hexdigest()
                      if performance_archive is not None else None)
    query = (stock, hedge, start, end, hedge_plan, market_policy, grid, weights, price_only,
             check_ledger, archive_digest)
    if not submitted and saved is not None and saved.request != query:
        st.info("設定已變更。請重新執行比較，才會顯示結果及適用的後續操作。")
        st.session_state.pop(HEDGE_HANDOFF_KEY, None)
        return
    if saved is None or submitted:
        st.session_state.pop("workbench_hedge_grid_ai_output", None)
    if submitted:
        st.session_state["workbench_hedge_grid_chart_run"] = st.session_state.get("workbench_hedge_grid_chart_run",0) + 1
        st.session_state.pop(STATE_KEY, None)
        st.session_state.pop(HEDGE_HANDOFF_KEY, None)
        try:
            allocation = _weights(weights[0]) if mode == "portfolio" else {}
            if allocation and weights[1] is None:
                raise ValueError("請填寫網格占非避險資金的比重。")
            levels, costs = grid
            if any(value is None for value in (*costs,hedge_plan.total,hedge_plan.reserve,hedge_plan.trade_cost_pct,
                                                hedge_plan.fixed_fraction_pct,*hedge_plan.risk_thresholds,
                                                *hedge_plan.risk_allocations_pct)):
                raise ValueError("請填完整本模式顯示的研究本金、預留資金、費用或避險參數。")
            (_, _, _, reserve, _), _, _ = grid_funding_rules(hedge_plan)
            portfolio = None
            if check_ledger or performance_archive is not None:
                if radar_reference(stock)[1] != "XTAI":
                    raise ValueError("帳本預算以台幣保存，請選擇台幣研究或取消帳本比對。")
                try:
                    ledger = read_ledger()
                except (ValueError, KeyError, RuntimeError) as error:
                    st.warning(failure_message(error,"目前無法核對投資組合的資金預算。"))
                    return
                try:
                    portfolio = grid_portfolio_context(
                        ledger, reserve, account_id=scope.local_id,
                        performance_archive=performance_archive.getvalue() if performance_archive is not None else None,
                    )
                except (KeyError, TypeError, RuntimeError) as error:
                    st.warning(failure_message(error,"目前無法核對投資組合的資金預算。"))
                    return
                if portfolio.funding_status is not True:
                    _render_grid_portfolio(portfolio)
                    st.warning("帳本資料不足，暫停預留資金試算。" if portfolio.funding_status is None
                               else "預留資金超出帳本可用預算。")
                    return
            history = read_hedge_grid_history(stock, hedge, start, end, portfolio_symbols=tuple(allocation),
                                              price_only=price_only)
            main = history.histories[history.primary]
            instrument = history.histories[history.hedge]
            portfolio_allocation = (GridPortfolioAllocation(weights[1],allocation,
                                    {symbol:history.histories[symbol] for symbol in allocation}) if allocation else None)
            market = classify_grid_market(history.market, market_policy)
            grid_plan = GridPlan(history.primary, 1, 2, levels, hedge_plan.total, 50, 2)
            result = compare_hedge_grid(main, instrument["Close"], grid_plan, hedge_plan, costs, extra_mode=mode,
                                        market_close=history.market, portfolio_allocation=portfolio_allocation,
                                        hedge_distributions=instrument["Dividends"], hedge_symbol=history.hedge)
            market_allows_research = market.loc[result.sessions[-1],"status"] == "eligible_for_research"
            evidence = None if price_only or not market_allows_research else capture_hedge_grid(
                history,result,market,grid_plan,hedge_plan,costs,market_policy,portfolio_allocation,STRATEGIES
            )
            display = (price_only_display(result,market,history.market,market_policy,hedge_plan)
                       if evidence is None else evidence.archive)
        except HedgeGridHistoryUnavailable as error:
            st.warning(str(error))
            st.caption("對沖使用所選區間可核對的歷史日線；診斷頁的單一正式收盤價不能代替整根日 K。"
                       "缺日線時不補造或默默改用前一天。")
            if not price_only:
                st.info("若交易日價格完整，可勾選「略過公司事件，僅做價格試算」後重跑。")
            return
        except ValueError as error:
            st.warning(str(error))
            return
        else:
            saved = SavedHedgeComparison(scope_key,query,history,result,market,portfolio,evidence,display)
        st.session_state[STATE_KEY] = saved
    if saved:
        _, _, ran_start, ran_end, ran_plan, *_ = saved.request
        st.caption(f"本次執行：{saved.history.primary}／{saved.history.hedge} · "
                   f"{ran_start:%Y-%m-%d} 至 {ran_end:%Y-%m-%d} · "
                   f"本金 {ran_plan.total:,.2f} · 避險預留 {ran_plan.reserve:,.2f}。")
        st.caption(f"樣本外最後計算日 {saved.result.sessions[-1]:%Y-%m-%d} · "
                   f"基礎來源：{saved.history.source}。交易所補入的日線另列於資料來源。")
        evidence = saved.evidence
        if saved.source_error:
            st.warning(f"{saved.source_error} 顯示同條件上次核對成功的歷史研究，請重新執行以更新。")
        if saved.history.price_only:
            st.warning("僅價格試算｜未納入股息、拆股及其他公司事件。這不是總報酬；"
                       "除權息或股數變動可能扭曲報酬、回撤與成交。僅供參考，無法封存、續查或交給 AI。")
        _results(saved.history,saved.result,saved.market,saved.portfolio,saved.display,
                 run_revision=st.session_state.get("workbench_hedge_grid_chart_run",0))
        if evidence is None:
            return
        _render_hedge_grid_chart(scope,saved.history,saved.result,evidence.archive)
        if not saved.source_error:
            render_hedge_grid_ai(evidence.archive,st.session_state.setdefault("workbench_hedge_grid_ai_output",{}),
                                 widget_key="workbench_hedge_grid_review")
        if st.toggle("查看逐筆模擬成交",key="workbench_hedge_grid_fill_open"):
            render_grid_fill_log(saved.result,STRATEGIES,evidence.archive["input"],key="workbench_grid_fills")
        with st.expander("歷史驗證紀錄"):
            st.text(evidence.evidence)
            st.download_button("下載研究快照 JSON",json_bytes(evidence.archive),
                               file_name=f"hedge-grid-{evidence.archive['input_digest'][:12]}.json",
                               mime="application/json",key="workbench_hedge_grid_download")
            if st.button("依本次快照重跑驗證",key="workbench_hedge_grid_verify"):
                try:
                    valid = verify_hedge_grid_archive(evidence.archive,evidence.symbol)
                except ValueError as error:
                    st.warning(str(error))
                else:
                    if valid:
                        st.success("重跑後的資產淨值與績效證據和本次快照一致。")
                    else:
                        st.warning("重跑結果和本次快照有差異，請保留原始證據。")
            if not saved.source_error:
                st.button("接續至研究工作流",key="workbench_hedge_grid_handoff",
                          on_click=open_research_with_evidence,
                          args=(st.session_state,HEDGE_HANDOFF_KEY,scope,evidence))
