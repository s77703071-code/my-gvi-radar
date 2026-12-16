"""Technical indicator backtest controls and result display."""

from datetime import datetime
from hashlib import sha256

from plotly.subplots import make_subplots
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .backtest import (
    _count_ma_cross_events,
    _normalize_ma_cross_pairs,
    _slice_history_for_date_range,
    analyze_indicator_backtest,
    build_backtest_coach_advice,
    compare_ma_execution_timing,
    compute_kline_indicator_frame,
    describe_backtest_conditions,
    run_strategy_backtest,
)
from .backtest_actions import add_dividend_entitlements, read_yahoo_action_history
from .backtest_calendar import TPEX_MARKET, check_daily_sessions, completed_session_dates, reference_market
from .tpex_market_sessions import check_tpex_daily_sessions
from .backtest_execution import (
    BOARD_LOT,
    BoardLotAccount,
    ordinary_settlement_dates,
    read_daily_price_limits,
    read_twse_order_history,
)
from .chart_quotes import calendar_period_start, download_chart_history
from .chart_tools import (
    _format_optional_cell,
)
from .foundation import feature_enabled
from .grid import (
    simulate_monthly_dca,
)
from .market_data import (
    calculate_chip_and_backtest,
)
from .strategy_watch_view import render_strategy_watches
from .strategy_panel_view import render_multi_symbol_study
from .official_close import TAIPEI
from .taiwan_cash_distributions import (
    ISSUER_FIELDS,
    StockDistributionRequired,
    read_issuer_stock_dividends,
    read_twse_cash_distributions,
    read_twse_distribution_detail,
)
from .taiwan_holidays import read_twse_calendar
from .taiwan_price_limits import read_twse_price_limits
from .tpex_cash_distributions import PAGE as TPEX_DIVIDEND_PAGE, read_tpex_cash_distributions
from .tpex_order_history import QUOTE_PAGE as TPEX_QUOTE_PAGE, read_tpex_order_history
from .tpex_trading_pauses import read_tpex_pauses
from .taiwan_trading_pauses import classify_pause_days, read_twse_pauses


def _render_company_action_research(ticker, index, indicator_args, entry, exit_rules, risk_ratio, costs, is_taiwan, next_open):
    st.markdown("#### 公司事件與含息績效")
    currency = "TWD" if is_taiwan else "USD"
    try:
        if len(index)<2:
            raise ValueError("公司事件對照至少需要兩筆日線。")
        history = read_yahoo_action_history(ticker,index,currency)
        frame = compute_kline_indicator_frame(history,**indicator_args)
        dates = history.index.strftime("%Y-%m-%d").tolist()
        rows = []
        for label, mode in (("策略同日收盤",False),("策略次日開盤",True)) if next_open else (("策略同日收盤",False),):
            fills = run_strategy_backtest(frame,entry,exit_rules,dates,risk_ratio,next_open=mode)
            analysis = analyze_indicator_backtest(frame,fills,*costs,"1日",is_taiwan)
            if analysis is None:
                raise ValueError("公司事件的日線無法用於本次回測。")
            comparisons = [(label,False)]
            if not rows:
                comparisons.append(("同標的買進持有",True))
            for name, benchmark in comparisons:
                result = add_dividend_entitlements(history,fills,analysis,*costs[:2],costs[3],benchmark=benchmark)
                metrics = analysis["benchmark_metrics"] if benchmark else analysis["strategy_metrics"]
                rows.append({"模式":name,"原幣":currency,"純價格報酬":f"{metrics['cumulative_return']:+.2%}",
                             "稅前股息權利":f"{result.dividend_entitlement.sum():,.2f}",
                             "含股息權利報酬":f"{result.ending_value/costs[0]-1:+.2%}",
                             "含股息權利最大回撤":f"{result.deepest_drawdown:.2%}"})
    except ValueError as error:
        st.info(str(error))
        return
    except (RuntimeError,ArithmeticError,KeyError,TypeError,OSError):
        st.info("暫時無法核對日線與公司事件。原回測結果仍可查看。")
        return
    st.dataframe(rows,hide_index=True,width="stretch")
    st.caption("Yahoo Finance 此次取用已反映股票分割的收盤價與事件。除息日前已持有才列入股息權利，"
               "依除息日入估值，維持稅前且未再投資。")
    events = history.loc[(history["Dividends"]>0) | (history["Stock Splits"]>0),["Dividends","Stock Splits"]]
    if not events.empty:
        with st.expander("查看來源回傳的公司事件"):
            st.dataframe(events.rename(columns={"Dividends":"每股現金股息","Stock Splits":"股票分割比率"}),
                         width="stretch")


def _board_distributions(ticker, start, end, content):
    try:
        with st.spinner("正在核對證交所除權息事件…"):
            if content is None:
                return read_twse_cash_distributions(ticker,start,end), {}
            events = read_issuer_stock_dividends(content,ticker,start,end)
            cash = read_twse_cash_distributions(ticker,start,end,stock_events=events)
            if any(event.ex_day<day<=event.delivery_day for event in events.values() for day in cash.keys()|events.keys()):
                raise ValueError("配股發放前另有除權息，需要核對待發放股數是否有參與權利。")
            return cash, events
    except StockDistributionRequired as event:
        st.info(str(event))
        try:
            detail = read_twse_distribution_detail(ticker,event.day)
        except ValueError:
            st.caption("目前無法核對證交所的配股明細。")
        else:
            with st.expander("查看證交所除權息明細"):
                st.markdown(f"[{event.day} 證交所報表]({detail.source})")
                st.caption(
                    f"現金股利每股 {detail.cash_per_share:f} 元。"
                    f"報表列示每千股無償配股 {detail.printed_bonus_per_thousand:f} 股，"
                    f"現金增資可認購 {detail.paid_subscription_per_thousand:f} 股"
                    f"（認購價每股 {detail.subscription_price:f} 元）。"
                    "精確配發股數及可交易日期請核對發行公司公告。"
                )
    except ValueError as error:
        st.info(str(error))
    return None, {}


def _render_board_lot_research(ticker, start, end, indicator_args, entry, exit_rules, target, costs, limit_content,
                               *, settled_cash=False, minimum_commission=0, check_pauses=False, public_limits=False,
                               check_dividends=False, stock_dividend_content=None, listing_notice_number=None):
    st.markdown("#### 台股整張委託試算")
    otc = ticker.endswith(".TWO")
    exchange = "櫃買中心" if otc else "證交所"
    report = None
    try:
        distributions, stock_events = (None, {})
        if check_dividends and not otc:
            distributions, stock_events = _board_distributions(ticker,start.date(),end.date(),stock_dividend_content)
        history_scope = {"stock_dividends":stock_events} if stock_events else {}
        with st.spinner(f"正在核對{exchange}原始日線與公司事件…"):
            full_pauses, partial_pauses, market_days, settlement_only = set(), set(), (), ()
            if otc:
                notice_options = {"listing_notice_number": listing_notice_number} if listing_notice_number else {}
                report = read_tpex_order_history(ticker, start, end, **notice_options)
                history = report.prices
                if check_pauses:
                    if end.date() >= datetime.now(TAIPEI).date():
                        raise ValueError("請選取已結束的日期核對暫停交易。")
                    sessions = sorted(set(history.index.date) | set(report.no_trade))
                    full_pauses, partial_pauses = classify_pause_days(
                        read_tpex_pauses(ticker, start.date(), end.date()), sessions,
                    )
                    if not full_pauses <= set(report.no_trade):
                        raise ValueError("櫃買停牌公告與官方當日成交資料不一致，暫停本次整張試算。")
                if check_dividends:
                    try:
                        distributions = read_tpex_cash_distributions(ticker,start.date(),end.date(),report)
                    except ValueError as error:
                        st.info(str(error))
            elif settled_cash or check_pauses:
                if (end.year - start.year) * 12 + end.month - start.month >= 6:
                    raise ValueError("證交所月資料一次最多核對六個月份。")
                if end.date() >= datetime.now(TAIPEI).date():
                    raise ValueError("請選取已結束的日期核對交割或暫停交易。")
                closed, settlement_only, _ = read_twse_calendar(start.date(), end.date())
                if check_pauses:
                    market_days = tuple(completed_session_dates(start, end, "XTAI", closed_dates=closed).date)
                    full_pauses, partial_pauses = classify_pause_days(
                        read_twse_pauses(ticker, start.date(), end.date()), market_days,
                    )
                history = read_twse_order_history(ticker,start,end,closed_dates=closed,paused_dates=full_pauses,
                                                  **history_scope)
            else:
                history = read_twse_order_history(ticker,start,end,**history_scope)
        if len(history) < 2:
            raise ValueError("整張委託試算至少需要兩個交易日。")
        dates = history.index.strftime("%Y-%m-%d")
        trading_days = tuple(history.index.date)
        market_previous = dict(zip(market_days[1:], market_days[:-1], strict=True))
        if otc:
            market_previous = dict(zip(trading_days,report.previous_sessions,strict=True))
        partial_indices = tuple(i for i, day in enumerate(trading_days) if day in partial_pauses)
        skipped = set(report.no_trade) if otc else full_pauses
        reopenings = tuple(i for i, day in enumerate(trading_days) if market_previous.get(day) in skipped)
        settlement_dates = (ordinary_settlement_dates(history.index, settlement_only, market_sessions=market_days)
                            if settled_cash else None)
        limits = report.bounds if otc else None
        if not otc and public_limits:
            with st.spinner("正在核對證交所每日股價升降幅度…"):
                report = read_twse_price_limits(ticker, history)
            limits = report.bounds
        elif not otc and limit_content is not None:
            limits = read_daily_price_limits(limit_content, ticker, history)
        options = {"price_limits": limits, "minimum_commission": minimum_commission,
                   "trading_dates": history.index, "settlement_dates": settlement_dates,
                   "partial_pause_indices": partial_indices, "stock_dividends": stock_events.values()}
        reopening_options = {"reopening_reason":"原預計成交日無成交，買進訊號已略過"} if otc else {}
        account = BoardLotAccount(*costs, **options, reopening_indices=reopenings, **reopening_options)
        benchmark = BoardLotAccount(*costs, **options)
        indicators = compute_kline_indicator_frame(history, **indicator_args)
        orders = run_strategy_backtest(
            indicators, entry, exit_rules, dates, target, next_open=True, execution_account=account,
        )
        benchmark_open = next((i for i in range(len(dates)) if i not in partial_indices), None)
        if benchmark_open is not None:
            benchmark.enter(benchmark_open, history["Open"].iloc[benchmark_open])
    except ValueError as error:
        st.info(str(error))
        return
    except (RuntimeError, ArithmeticError, KeyError, TypeError, OSError):
        st.info(f"暫時無法核對{exchange}原始日線或公司事件。")
        return
    distributions_by_path = {}
    comparisons = []
    for label, ledger in (("本次自訂策略", account), ("期初買進持有", benchmark)):
        if stock_events:
            ledger.finish_stock_distributions(end)
        if settled_cash:
            ledger.settle_at_period_end(end)
        equity = ledger.equity(history["Close"])
        peak = equity.cummax().clip(lower=costs[0])
        summary = {
            "模式": label, "期末台幣資產": round(equity.iloc[-1], 2),
            "期末現金": round(float(ledger.cash), 2), "期末股數": ledger.shares,
            "總報酬": f"{equity.iloc[-1]/costs[0]-1:+.2%}",
            "最大回撤": f"{(equity/peak-1).min():.2%}", "不足一張筆數": len(ledger.declined),
        }
        if limits is not None:
            summary["漲跌停未成交次數"] = sum("漲停" in item[2] or "跌停" in item[2] for item in ledger.restricted)
        if check_pauses:
            summary["停牌影響委託"] = sum("停牌" in item[2] or "暫停交易" in item[2] for item in ledger.restricted)
        if settled_cash:
            summary["期末未收交割款"] = round(float(ledger.outstanding_cash), 2)
            summary["等候交割而略過"] = len(ledger.settlement_blocks)
        if stock_events:
            summary["期末待發放股數"] = ledger.pending_shares
            summary["期末不足一張股數"] = ledger.shares % BOARD_LOT
        if distributions is not None:
            including, amounts = ledger.equity_with_distributions(history["Close"], distributions)
            distributions_by_path[label] = amounts
            peak_including = including.cummax().clip(lower=costs[0])
            summary.update({
                "股息權利（稅前 TWD）": format(sum(amounts.values()), ",.6f"),
                "含息資產（TWD）": round(including.iloc[-1], 2),
                "含息報酬": f"{including.iloc[-1] / costs[0] - 1:+.2%}",
                "含息最大回撤": f"{(including / peak_including - 1).min():.2%}",
            })
        comparisons.append(summary)
    st.dataframe(comparisons, hide_index=True, width="stretch")
    if account.fills or account.declined or account.restricted:
        with st.expander("查看整張成交及未成交紀錄"):
            details = [{"日期": dates[i], "動作": side, "股數": quantity, "剩餘現金": round(cash, 2)}
                       for i, side, quantity, _, cash in account.fills]
            wait_days = set(account.settlement_blocks)
            details += [{"日期": dates[i], "動作": "等候交割略過" if i in wait_days else "資金不足略過",
                         "一張所需資金": round(required, 2),
                         "剩餘現金": round(cash, 2)} for i, required, cash in account.declined]
            details += [{"日期": dates[i], "動作": side, "未成交原因": reason}
                        for i, side, reason in account.restricted]
            st.dataframe(sorted(details, key=lambda row: row["日期"]), hide_index=True, width="stretch")
    if orders.attrs.get("unfilled_signal"):
        st.caption(f"期末仍有待處理的{orders.attrs['unfilled_signal']}訊號。")
    st.caption(f"每張 1,000 股，不借款、不當沖。以{exchange}原始價格模擬，計入本次設定的費用與滑價。"
               "期末依收盤價估值。逐筆撮合未納入。")
    if distributions is not None:
        st.caption("除息日前已持有的股數才列股息權利。股息按稅前金額計算且未再投入。"
                   "遇到沒有日線的除息日，持倉沿用最後有效的收盤估值。")
        if otc:
            st.markdown(f"[櫃買中心除權除息計算結果表]({TPEX_DIVIDEND_PAGE})")
        else:
            st.markdown("[證交所除權除息計算結果表](https://www.twse.com.tw/zh/announcement/ex-right/twt49u.html)")
        if distributions:
            with st.expander("查看整張除息明細"):
                st.dataframe([{
                    "除息日": day.isoformat(), "每股股息（TWD）": format(value, "f"),
                    **{label: format(amounts.get(pd.Timestamp(day), 0), "f")
                       for label, amounts in distributions_by_path.items()},
                } for day, value in sorted(distributions.items())], hide_index=True, width="stretch")
    if stock_events:
        st.caption("配股依除權日前已交付的股數計入。待發放股數以收盤價估值，"
                   "發放日收盤後列入持倉，可在之後的整張賣出訊號成交。不足一張的股數留在帳本。"
                   "畸零股折現採公告單價且元以下捨去，按新股發放日入帳。")
        exchange_only = history.attrs.get("exchange_only_price_dates",())
        if exchange_only:
            st.caption("以下日期的第二來源未回傳價格，成交及估值採證交所原始日線。"
                       + "、".join(day.isoformat() for day in exchange_only))
        with st.expander("查看配股與畸零股折現"):
            for day, event in sorted(stock_events.items()):
                st.markdown(f"[{day} 發行公司公告]({event.source})")
                st.caption(f"每千股配發 {event.stock_per_thousand:f} 股，新股發放日 {event.delivery_day}。")
                st.dataframe([{"模式": label, "獲配股數": ledger.stock_rights.get(day,(0,0))[0],
                               "畸零股折現（TWD）": int(ledger.stock_rights.get(day,(0,0))[1])}
                              for label, ledger in (("本次自訂策略",account),("期初買進持有",benchmark))],
                             hide_index=True, width="stretch")
    if settled_cash:
        st.caption("買進時先保留全額。賣出款於成交後第二個交割營業日計入已交割現金，"
                   "可自之後的開盤再投入。資產含未收交割款。採保守現金口徑，未模擬券商款項互抵。")
        st.markdown("[證交所款券交割作業](https://www.twse.com.tw/zh/clearing/clearing/operations.html)")
    else:
        st.caption("賣出款在成交後直接成為試算可用現金。")
    if minimum_commission:
        st.caption(f"每筆手續費取比例費用及最低手續費 NT$ {minimum_commission:,.2f} 的較高值。")
    if check_pauses:
        st.caption(f"整日停牌 {len(full_pauses)} 日、盤中或開收盤停牌 {len(partial_pauses)} 日。"
                   "整日停牌保留空缺，原定停牌日的買單略過，待賣委託可在後續可成交日處理。"
                   "當日有部分停牌時，日線無法重建撮合，試算略過當日成交。"
                   f"股票期末估值採最後有效收盤（{dates[-1]}）。")
        if full_pauses or partial_pauses:
            with st.expander("查看停牌日期"):
                st.dataframe([{"日期": day.isoformat(), "狀態": "整日停牌" if day in full_pauses else "部分交易時段停牌"}
                              for day in sorted(full_pauses | partial_pauses)], hide_index=True, width="stretch")
        if otc:
            st.markdown("[櫃買中心暫停與恢復交易歷史資料](https://www.tpex.org.tw/zh-tw/announce/market/halt/historical.html)")
        else:
            st.markdown("[證交所暫停與恢復交易歷史資料](https://www.twse.com.tw/zh/trading/historical/twtawu.html)")
    if otc:
        if distributions is None:
            st.caption("本次上櫃試算採價格報酬。")
        st.caption("實際排隊撮合未納入上櫃試算。" if check_pauses else "尚未核對部分時段停牌及實際排隊撮合。")
        if report.no_trade:
            st.caption("官方行情無成交日已排除。" + "、".join(day.isoformat() for day in report.no_trade))
    if limits is not None:
        if report is not None:
            st.caption(f"漲跌停資料由{exchange}逐日核對，共 {len(limits)} 個交易日。"
                       f"查核完成 {report.observed_at.isoformat()}，資料指紋 {report.fingerprint}。")
            if otc:
                st.markdown(f"[櫃買中心上櫃股票行情]({TPEX_QUOTE_PAGE})")
                prior_reports = {
                    day: prior.isoformat() if prior else "依初次掛牌公告"
                    for day, prior in zip(dates, report.previous_sessions, strict=True)
                }
                if report.listing_notice:
                    st.markdown(f"[櫃買中心初次掛牌公告]({report.listing_notice.source})")
            else:
                st.markdown("[證交所股價升降幅度](https://www.twse.com.tw/zh/trading/delivery/twt84u.html)")
            with st.expander("查看逐日漲跌停依據"):
                st.dataframe([{
                    "日期": day, "漲跌幅": "有限制" if upper is not None else "已核對首五日無限制",
                    "漲停價": format(upper, "f") if upper is not None else None,
                    "跌停價": format(lower, "f") if lower is not None else None,
                    **({"前一交易日報表":prior_reports[day]} if otc else {}),
                } for day, (upper, lower) in zip(dates, limits, strict=True)], hide_index=True, width="stretch")
        else:
            st.caption(f"漲跌停資料由使用者匯入，共 {len(limits)} 個交易日，檔案 SHA-256 {sha256(limit_content).hexdigest()}。")
        st.caption("觸及漲停的買單略過，跌停賣單保留部位並於後續交易日開盤重試。滑價列入資金成本。")
    else:
        st.caption("未匯入漲跌停資料，本次整張試算未驗證漲跌停成交限制。")
    if otc:
        st.markdown("[櫃買中心上櫃交易制度](https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/system.html)")
    else:
        st.markdown("[臺灣證券交易所交易制度](https://www.twse.com.tw/zh/products/system/trading.html)")


def render_backtest(c_name, cfg, df_chart, explanation_style, grid_advice_metrics, is_tw_stock, selected_stock, selected_tf):
    render_strategy_watches(st.session_state.get("auth_user"),selected_stock)
    render_multi_symbol_study(st.session_state.get("auth_user"), selected_stock, is_tw_stock)
    st.markdown(f"### 🧪 【{c_name}】技術指標多空策略與動態停損回測器 (3.12 版)")
    calendar_months = cfg.get("calendar_months")
    chart_start = pd.Timestamp(df_chart.index[0])
    if calendar_months:
        chart_start = calendar_period_start(chart_start, calendar_months)
    conditions_tab, execution_tab = st.tabs(("期間與條件", "執行與結果"))
    with conditions_tab:
        default_bt_start = chart_start.date()
        default_bt_end = pd.Timestamp(df_chart.index[-1]).date()
        bt_date_selection = st.date_input(
            "本次回測資料起訖日",
            value=(default_bt_start, default_bt_end),
            key=f"bt_date_range_{selected_stock}_{selected_tf}",
            format="YYYY-MM-DD",
            help="預設使用目前圖表已有資料的完整期間；若輸入範圍超出圖表資料，系統會按目前 K 線週期重新下載。",
        )
        if isinstance(bt_date_selection, (tuple, list)):
            if len(bt_date_selection) >= 2:
                bt_start_date, bt_end_date = bt_date_selection[0], bt_date_selection[1]
            elif len(bt_date_selection) == 1:
                bt_start_date, bt_end_date = bt_date_selection[0], default_bt_end
            else:
                bt_start_date, bt_end_date = default_bt_start, default_bt_end
        else:
            bt_start_date, bt_end_date = bt_date_selection, bt_date_selection
        if bt_start_date > bt_end_date:
            st.warning("起始日期晚於結束日期，已自動對調日期。")
            bt_start_date, bt_end_date = bt_end_date, bt_start_date
        st.caption(
            f"目前 K 線週期：{selected_tf}；均線數字代表 K 棒資料根數，例如週線的 20 根是 20 週線，不是 20 個日曆天。"
        )
        bt_col1, bt_col2 = st.columns(2)

        with bt_col1:
            st.markdown("##### 🟢 進場條件")
            entry_indicator_options = [
                "均線 MA", "五線排列", "KD", "MACD", "成交量", "RSI", "布林通道",
                "BIAS 乖離率", "ATR 波動幅度", "OBV 能量潮", "CCI 順勢指標",
                "DMI／ADX 趨勢強度", "EMA12／EMA26",
            ]
            entry_selected_indicators = st.multiselect(
                "選擇要使用的進場指標",
                options=entry_indicator_options,
                default=["均線 MA"],
                key="bt_entry_indicators",
                help="只顯示已選指標的設定；未選指標不會加入買進條件。",
            )
            st.caption("多個進場條件可選擇同時成立（ALL）或任一成立（ANY）。")
            entry_ma_mode, entry_ma_p = "停用", 20
            entry_five_ma_mode = "停用"
            entry_kd_mode = entry_macd_mode = entry_vol_mode = "停用"
            entry_rsi_mode = entry_bb_mode = entry_bias_mode = "停用"
            entry_atr_mode = entry_obv_mode = entry_cci_mode = "停用"
            entry_adx_mode = entry_ema_mode = "停用"
            entry_atr_pct_limit, entry_adx_threshold = 4.0, 20.0
            entry_ma_cross_pairs = []
            exit_ma_cross_pairs = []
            default_cross_pairs = [
                (5, 20), (10, 20), (10, 60), (20, 60), (20, 120),
                (60, 120), (60, 240), (5, 60), (20, 240), (120, 240),
            ]
            if "均線 MA" in entry_selected_indicators:
                entry_ma_mode = st.selectbox(
                    "均線買進方式", ["停用", "突破均線", "站穩均線上"], index=1,
                    key="bt_entry_ma_sel_v2",
                )
                entry_ma_p = st.number_input(
                    "買進均線資料根數", min_value=1, max_value=240, value=20,
                    key="bt_entry_ma_p",
                )
                with st.expander("新增多組均線黃金交叉買進條件", expanded=False):
                    st.caption("快線由下往上穿越慢線時成立；最多可設定 10 組。")
                    entry_ma_cross_count = st.number_input(
                        "買進交叉組數", min_value=0, max_value=10, value=0, step=1,
                        key="bt_entry_ma_cross_count",
                    )
                    invalid_entry_cross = False
                    for pair_index in range(int(entry_ma_cross_count)):
                        fast_default, slow_default = default_cross_pairs[pair_index]
                        pair_cols = st.columns(2)
                        with pair_cols[0]:
                            fast_period = st.number_input(
                                f"第 {pair_index + 1} 組快線資料根數", min_value=1,
                                max_value=240, value=fast_default, step=1,
                                key=f"bt_entry_ma_cross_fast_{pair_index + 1}",
                            )
                        with pair_cols[1]:
                            slow_period = st.number_input(
                                f"第 {pair_index + 1} 組慢線資料根數", min_value=1,
                                max_value=240, value=slow_default, step=1,
                                key=f"bt_entry_ma_cross_slow_{pair_index + 1}",
                            )
                        if fast_period >= slow_period:
                            invalid_entry_cross = True
                        else:
                            entry_ma_cross_pairs.append((int(fast_period), int(slow_period)))
                    entry_ma_cross_pairs = _normalize_ma_cross_pairs(entry_ma_cross_pairs)
                    if invalid_entry_cross:
                        st.warning("快線資料根數必須小於慢線；不符合的組別會略過。")
            if "五線排列" in entry_selected_indicators:
                entry_five_ma_mode = "五線開花"
                st.caption("五線開花：MA5＞MA10＞MA20＞MA60＞MA120，且均線同步上升時進場。")
            if "KD" in entry_selected_indicators:
                entry_kd_mode = "黃金交叉"
                st.caption("KD：K 線由下往上穿越 D 線時進場。")
            if "MACD" in entry_selected_indicators:
                entry_macd_mode = "黃金交叉"
                st.caption("MACD：DIF 由下往上穿越訊號線時進場。")
            if "成交量" in entry_selected_indicators:
                entry_vol_mode = st.selectbox(
                    "成交量條件", ["停用", "爆量 (大於20日均量1.5倍)", "爆量 (大於20日均量2.0倍)"],
                    index=1, key="bt_entry_vol_sel_v2",
                )
            if "RSI" in entry_selected_indicators:
                entry_rsi_mode = st.selectbox(
                    "RSI 條件", ["停用", "超賣回升 (RSI向上突破30)", "強勢突破 (RSI向上突破50)"],
                    index=1, key="bt_entry_rsi_sel_v2",
                )
            if "布林通道" in entry_selected_indicators:
                entry_bb_mode = st.selectbox(
                    "布林通道條件", ["停用", "突破布林上軌", "觸及布林下軌反彈"],
                    index=1, key="bt_entry_bb_sel_v2",
                )
            if "BIAS 乖離率" in entry_selected_indicators:
                entry_bias_mode = st.selectbox(
                    "BIAS 條件", ["停用", "向上突破 0%", "自 −5% 向上回升"],
                    index=1, key="bt_entry_bias_sel_v2",
                )
            if "ATR 波動幅度" in entry_selected_indicators:
                entry_atr_mode = "低波動篩選"
                entry_atr_pct_limit = st.number_input(
                    "ATR／收盤價上限（%）", min_value=0.1, max_value=30.0,
                    value=4.0, step=0.1, key="bt_entry_atr_limit",
                    help="只在 ATR 相對收盤價不高於此數值時允許進場。",
                )
            if "OBV 能量潮" in entry_selected_indicators:
                entry_obv_mode = "OBV 高於前一根"
                st.caption("OBV：能量潮高於前一根 K 棒時進場。")
            if "CCI 順勢指標" in entry_selected_indicators:
                entry_cci_mode = st.selectbox(
                    "CCI 條件", ["停用", "上穿 −100", "上穿 0"], index=1,
                    key="bt_entry_cci_sel_v2",
                )
            if "DMI／ADX 趨勢強度" in entry_selected_indicators:
                entry_adx_mode = "趨勢增強且 +DI 領先"
                entry_adx_threshold = st.number_input(
                    "ADX 趨勢強度門檻", min_value=5.0, max_value=60.0,
                    value=20.0, step=1.0, key="bt_entry_adx_threshold",
                )
            if "EMA12／EMA26" in entry_selected_indicators:
                entry_ema_mode = "EMA12 黃金交叉 EMA26"
                st.caption("EMA：短期 EMA12 向上穿越 EMA26 時進場。")
            entry_match_mode = st.radio(
                "買進訊號判定邏輯",
                options=["同時滿足所有選定條件 (ALL)", "任一滿足即買進 (ANY)"],
                index=0, key="bt_match",
            )

        with bt_col2:
            st.markdown("##### 🔴 離場與風險控制")
            stop_loss_pct = st.number_input("固定停損幅度 (%)", min_value=0.0, max_value=50.0, value=5.0, step=0.5, key="bt_sl")
            trailing_stop_pct = st.number_input("最高價移動回撤幅度 (%)", min_value=0.0, max_value=50.0, value=8.0, step=0.5, key="bt_trail")
            bt_rr_enabled = st.checkbox(
                "買點成立後啟用風險報酬停利目標（預設 1:3）",
                value=True, key="bt_rr_enabled",
                help="停利價會依進場價與價格型停損距離計算；停損條件不會被移除。"
            )
            bt_rr_multiple = st.number_input(
                "目標報酬倍數（風險 1，報酬 X）",
                min_value=0.5, max_value=10.0, value=3.0, step=0.5,
                key="bt_rr_multiple", disabled=not bt_rr_enabled,
                help="預設 3 代表風險報酬比 1:3；可改成 1.5、2、4 等。"
            )
            exit_indicator_options = entry_indicator_options
            exit_selected_indicators = st.multiselect(
                "選擇要使用的離場指標",
                options=exit_indicator_options,
                default=["均線 MA"],
                key="bt_exit_indicators",
                help="只顯示已選指標的設定；未選指標不會加入平倉條件。固定與移動停損獨立運作。",
            )
            exit_ma_mode, exit_ma_p = "停用", 20
            exit_five_ma_mode = "停用"
            exit_kd_mode = exit_macd_mode = exit_vol_mode = "停用"
            exit_rsi_mode = exit_bb_mode = exit_bias_mode = "停用"
            exit_obv_mode = exit_cci_mode = exit_adx_mode = exit_ema_mode = "停用"
            exit_adx_threshold = 20.0
            exit_atr_stop_multiple = 0.0
            exit_ma_cross_pairs = []
            if "均線 MA" in exit_selected_indicators:
                exit_ma_mode = st.selectbox(
                    "均線平倉方式", ["停用", "跌破均線"], index=1, key="bt_exit_ma_sel_v2",
                )
                exit_ma_p = st.number_input(
                    "賣出均線資料根數", min_value=1, max_value=240, value=20,
                    key="bt_exit_ma_p",
                )
                with st.expander("新增多組均線死亡交叉平倉條件", expanded=False):
                    st.caption("快線由上往下跌破慢線時成立；最多可設定 10 組。")
                    exit_ma_cross_count = st.number_input(
                        "平倉交叉組數", min_value=0, max_value=10, value=0, step=1,
                        key="bt_exit_ma_cross_count",
                    )
                    invalid_exit_cross = False
                    for pair_index in range(int(exit_ma_cross_count)):
                        fast_default, slow_default = default_cross_pairs[pair_index]
                        pair_cols = st.columns(2)
                        with pair_cols[0]:
                            fast_period = st.number_input(
                                f"第 {pair_index + 1} 組快線資料根數", min_value=1,
                                max_value=240, value=fast_default, step=1,
                                key=f"bt_exit_ma_cross_fast_{pair_index + 1}",
                            )
                        with pair_cols[1]:
                            slow_period = st.number_input(
                                f"第 {pair_index + 1} 組慢線資料根數", min_value=1,
                                max_value=240, value=slow_default, step=1,
                                key=f"bt_exit_ma_cross_slow_{pair_index + 1}",
                            )
                        if fast_period >= slow_period:
                            invalid_exit_cross = True
                        else:
                            exit_ma_cross_pairs.append((int(fast_period), int(slow_period)))
                    exit_ma_cross_pairs = _normalize_ma_cross_pairs(exit_ma_cross_pairs)
                    if invalid_exit_cross:
                        st.warning("快線資料根數必須小於慢線；不符合的組別會略過。")
            if "五線排列" in exit_selected_indicators:
                exit_five_ma_mode = "排列失序"
                st.caption("任一均線排列不再維持 MA5＞MA10＞MA20＞MA60＞MA120 時離場。")
            if "KD" in exit_selected_indicators:
                exit_kd_mode = "死亡交叉"
                st.caption("KD：K 線由上往下跌破 D 線時離場。")
            if "MACD" in exit_selected_indicators:
                exit_macd_mode = "死亡交叉"
                st.caption("MACD：DIF 由上往下跌破訊號線時離場。")
            if "成交量" in exit_selected_indicators:
                exit_vol_mode = st.selectbox(
                    "成交量離場條件", ["停用", "極端爆量倒貨 (大於20日均量2.5倍)"],
                    index=1, key="bt_exit_vol_sel_v2",
                )
            if "RSI" in exit_selected_indicators:
                exit_rsi_mode = st.selectbox(
                    "RSI 離場條件", ["停用", "超買警戒 (RSI跌破70)"],
                    index=1, key="bt_exit_rsi_sel_v2",
                )
            if "布林通道" in exit_selected_indicators:
                exit_bb_mode = st.selectbox(
                    "布林通道離場條件", ["停用", "跌破布林下軌", "觸及上軌拉回", "站上布林中軌"],
                    index=1, key="bt_exit_bb_sel_v2",
                )
            if "BIAS 乖離率" in exit_selected_indicators:
                exit_bias_mode = st.selectbox(
                    "BIAS 離場條件", ["停用", "跌破 0%", "高檔回落並跌破 +5%"],
                    index=1, key="bt_exit_bias_sel_v2",
                )
            if "ATR 波動幅度" in exit_selected_indicators:
                exit_atr_stop_multiple = st.number_input(
                    "ATR 停損倍數", min_value=0.5, max_value=10.0,
                    value=2.0, step=0.5, key="bt_exit_atr_multiple",
                    help="以進場時 ATR 固定停損價：進場價減去 ATR × 倍數。",
                )
            if "OBV 能量潮" in exit_selected_indicators:
                exit_obv_mode = "OBV 低於前一根"
                st.caption("OBV：能量潮低於前一根 K 棒時離場。")
            if "CCI 順勢指標" in exit_selected_indicators:
                exit_cci_mode = st.selectbox(
                    "CCI 離場條件", ["停用", "跌破 +100", "跌破 0"],
                    index=1, key="bt_exit_cci_sel_v2",
                )
            if "DMI／ADX 趨勢強度" in exit_selected_indicators:
                exit_adx_mode = st.selectbox(
                    "DMI／ADX 離場條件", ["停用", "+DI 跌破 −DI", "ADX 低於門檻"],
                    index=1, key="bt_exit_adx_sel_v2",
                )
                if exit_adx_mode == "ADX 低於門檻":
                    exit_adx_threshold = st.number_input(
                        "ADX 離場強度門檻", min_value=5.0, max_value=60.0,
                        value=20.0, step=1.0, key="bt_exit_adx_threshold",
                    )
            if "EMA12／EMA26" in exit_selected_indicators:
                exit_ema_mode = "EMA12 死亡交叉 EMA26"
                st.caption("EMA：EMA12 向下跌破 EMA26 時離場。")
            if bt_rr_enabled and stop_loss_pct <= 0 and trailing_stop_pct <= 0 and exit_atr_stop_multiple <= 0:
                st.warning("目前沒有價格型停損距離，風險報酬停利目標不會生效。")
            else:
                st.caption("價格停損與指標離場可同時運作；指標未勾選時不會加入策略。")
    with execution_tab:
        with st.expander("💰 績效分析設定（本金與交易成本）", expanded=False):
            cost_cols = st.columns(4)
            with cost_cols[0]:
                bt_initial_capital = st.number_input("回測初始資金", min_value=1000, max_value=1000000000,
                                                      value=100000, step=10000, key="bt_initial_capital")
            with cost_cols[1]:
                bt_commission_pct = st.number_input("手續費（每邊，%）", min_value=0.0, max_value=5.0,
                                                    value=0.1425 if is_tw_stock else 0.0, step=0.01,
                                                    format="%.4f", key="bt_commission_pct")
            with cost_cols[2]:
                bt_sell_tax_pct = st.number_input("賣出交易稅（%）", min_value=0.0, max_value=5.0,
                                                  value=0.3 if is_tw_stock else 0.0, step=0.01,
                                                  format="%.3f", key="bt_sell_tax_pct")
            with cost_cols[3]:
                bt_slippage_pct = st.number_input("滑價（每邊，%）", min_value=0.0, max_value=5.0,
                                                  value=0.05, step=0.01, format="%.2f",
                                                  key="bt_slippage_pct")
            st.caption("成本按每次買進／賣出分別估算；台股預設值可依券商折扣、標的與交易方式調整。")

        compare_execution = False
        custom_timing = False
        check_company_actions = False
        check_board_lot = False
        settled_cash = False
        minimum_commission = 0.0
        check_pauses = False
        public_limits = False
        board_dividends = False
        stock_dividend_file = None
        listing_notice_number = None
        daily_limit_file = None
        market_calendar = None
        verify_daily_sessions = False
        if selected_tf == "1日":
            if feature_enabled("GVI_BACKTEST_SESSION_COVERAGE"):
                market_calendar = reference_market(selected_stock, is_tw_stock)
                if market_calendar:
                    verify_daily_sessions = st.checkbox(
                        "核對交易日日線完整性", value=False,
                        help=f"採用 {market_calendar[1]} 的參照日曆。缺日或尚未收盤時會暫停本次回測。"
                    )
            if feature_enabled("GVI_BACKTEST_COMPANY_ACTIONS"):
                check_company_actions = st.checkbox("附加除權息與股息權利驗證",value=False)
            if (is_tw_stock and selected_stock.endswith(".TW")
                    and feature_enabled("GVI_BACKTEST_TWSE_BOARD_LOT")):
                check_board_lot = st.checkbox(
                    "附加台股整張委託試算（確認為每張 1,000 股的上市普通股）",
                    value=False, key=f"bt_board_lot_{selected_stock}",
                )
                if check_board_lot:
                    if feature_enabled("GVI_BACKTEST_TWSE_PAUSES"):
                        check_pauses = st.checkbox("核對證交所暫停與恢復交易",
                                                   key=f"bt_halt_dates_{selected_stock}")
                    if feature_enabled("GVI_BACKTEST_TWSE_PUBLIC_LIMITS"):
                        public_limits = st.checkbox("從證交所核對逐日漲跌停", key=f"bt_public_limits_{selected_stock}")
                    if feature_enabled("GVI_BACKTEST_TWSE_DIVIDENDS"):
                        board_dividends = st.checkbox("納入整張現金股息權利", key=f"bt_board_dividends_{selected_stock}")
                        if board_dividends and feature_enabled("GVI_BACKTEST_TWSE_STOCK_DIVIDENDS"):
                            stock_dividend_file = st.file_uploader(
                                "股利配股公告 CSV（選填）", type=["csv"],
                                key=f"bt_stock_dividends_{selected_stock}",
                                help="請依發行公司的最終公告輸入。UTF-8 CSV 欄位為 "
                                     + "、".join(ISSUER_FIELDS) + "。日期用 YYYY-MM-DD。",
                            )
                    if not public_limits:
                        daily_limit_file = st.file_uploader(
                            "逐日漲跌停 CSV（選填）", type=["csv"], key=f"bt_daily_limits_{selected_stock}",
                            help="請匯入經授權資料中涵蓋本次期間的各交易日。"
                                 "UTF-8 欄位為交易日、股票代號、漲跌幅狀態、漲停價、跌停價。"
                                 "已核對停牌時，請排除整日停牌的日期。"
                                 "日期用 YYYY-MM-DD，狀態為有限制或無漲跌幅限制。"
                                 "無漲跌幅限制的價格欄留空。",
                        )
                    if feature_enabled("GVI_BACKTEST_SETTLEMENT_RESEARCH"):
                        cash_column, fee_column = st.columns(2)
                        settled_cash = cash_column.checkbox("只用已交割現金再投入",
                            key=f"bt_settled_cash_{selected_stock}")
                        minimum_commission = fee_column.number_input("每筆最低手續費（TWD）",
                            min_value=0.0, value=0.0, step=1.0, key=f"bt_minimum_commission_{selected_stock}")
            if (is_tw_stock and selected_stock.endswith(".TWO")
                    and feature_enabled("GVI_BACKTEST_TPEX_BOARD_LOT")):
                check_board_lot = st.checkbox(
                    "附加上櫃整張委託試算（確認為每張 1,000 股的上櫃普通股）",
                    value=False, key=f"bt_board_lot_{selected_stock}",
                )
                if check_board_lot:
                    board_dividends = st.checkbox("核對上櫃現金股息權利", key=f"bt_board_dividends_{selected_stock}")
                    if feature_enabled("GVI_BACKTEST_TPEX_LISTING_NOTICE"):
                        listing_notice_number = st.text_input(
                            "櫃買中心初次掛牌公文字號（選填）", max_chars=11,
                            key=f"bt_tpex_listing_notice_{selected_stock}",
                            help="若試算涵蓋適用首五個交易日無漲跌幅限制的初次上櫃期間，請填公告上的 11 位數字。",
                        ).strip()
                    if feature_enabled("GVI_BACKTEST_TPEX_PAUSES"):
                        check_pauses = st.checkbox("核對櫃買中心暫停與恢復交易",
                                                   key=f"bt_halt_dates_{selected_stock}")
            if feature_enabled("GVI_BACKTEST_CUSTOM_EXECUTION_TIMING"):
                choice = st.selectbox("附加成交時點比較", ("關閉","MA5／MA20","本次自訂條件"))
                compare_execution = choice!="關閉"
                custom_timing = choice=="本次自訂條件"
            else:
                compare_execution = st.checkbox("附加比較 MA5／MA20 的同日收盤與次日開盤成交", value=False)
            if compare_execution:
                if custom_timing:
                    st.caption("沿用本次自訂條件、本金及費用。收盤確認的訊號可在下一筆日線開盤模擬成交，"
                               "盤中觸及的停損及停利依當日開盤價與價位門檻驗證。")
                else:
                    st.caption("使用相同日線、本金及費用，固定以 MA5／MA20 交叉進出。")

        if st.button(f"🚀 開始執行【{c_name}】全指標量化回測", type="primary", use_container_width=True, key="run_bt_btn"):
            chart_end = pd.Timestamp(df_chart.index[-1]).date()
            requested_start = pd.Timestamp(bt_start_date)
            requested_end = pd.Timestamp(bt_end_date)
            if bt_start_date < chart_start.date() or bt_end_date > chart_end:
                try:
                    with st.spinner("正在下載您指定日期範圍的歷史 K 線資料…"):
                        raw_backtest = download_chart_history(
                            selected_stock, cfg, start=requested_start, end=requested_end
                        )
                    if raw_backtest is None:
                        df_backtest = df_chart.iloc[0:0].copy()
                        st.warning("資料來源沒有回傳這段期間的 K 線；請確認日期範圍或目前週期的歷史資料限制。")
                    else:
                        df_backtest, _, _ = calculate_chip_and_backtest(
                            selected_stock, raw_backtest, selected_tf
                        )
                        df_backtest = _slice_history_for_date_range(
                            df_backtest, bt_start_date, bt_end_date
                        )
                except Exception as period_download_error:
                    df_backtest = df_chart.iloc[0:0].copy()
                    st.warning(f"指定期間資料下載失敗：{period_download_error}")
            else:
                df_backtest = _slice_history_for_date_range(
                    df_chart, bt_start_date, bt_end_date
                )

            if calendar_months:
                period_starts = df_backtest.index.map(lambda date: calendar_period_start(date, calendar_months))
                df_backtest = df_backtest.loc[period_starts >= requested_start]
                st.caption("只採用日期範圍內已結束且每月都有有效資料的完整週期。")
            if verify_daily_sessions:
                tpex = market_calendar[0] == TPEX_MARKET
                try:
                    if tpex:
                        coverage = check_tpex_daily_sessions(df_backtest.index,selected_stock,
                                                            bt_start_date,bt_end_date)
                        session_count = coverage.sessions
                    else:
                        session_count = check_daily_sessions(
                            df_backtest.index, requested_start, requested_end, market_calendar[0]
                        )
                except ValueError as error:
                    st.warning(f"交易日核對未通過。{error}")
                    return
                if tpex:
                    st.caption(f"已比對櫃買指數與個股成交報表的 {session_count} 個交易日。"
                               "委託限制及實際成交仍需查證。")
                    with st.expander("櫃買交易日來源紀錄"):
                        st.dataframe([
                            {"月份":report.month.strftime("%Y-%m"),"來源":report.source,"SHA-256":report.sha256}
                            for report in coverage.reports
                        ],hide_index=True,column_config={"來源":st.column_config.LinkColumn("來源")})
                else:
                    st.caption(f"已核對 {market_calendar[1]} 參照日曆的 {session_count} 筆日線日期。"
                               "個股停牌、委託限制及實際成交仍需查證。")

            if "分鐘" in selected_tf:
                backtest_date_strings = df_backtest.index.strftime("%m-%d %H:%M").tolist()
            else:
                backtest_date_strings = df_backtest.index.strftime("%Y-%m-%d").tolist()

            entry_conds = {
                'ma_mode': entry_ma_mode,
                'ma_p': entry_ma_p,
                'ma_cross_pairs': entry_ma_cross_pairs,
                'five_ma_mode': entry_five_ma_mode,
                'kd_mode': entry_kd_mode,
                'macd_mode': entry_macd_mode,
                'vol_mode': entry_vol_mode,
                'rsi_mode': entry_rsi_mode,
                'bb_mode': entry_bb_mode,
                'bias_mode': entry_bias_mode,
                'atr_mode': entry_atr_mode,
                'atr_pct_limit': float(entry_atr_pct_limit),
                'obv_mode': entry_obv_mode,
                'cci_mode': entry_cci_mode,
                'adx_mode': entry_adx_mode,
                'adx_threshold': float(entry_adx_threshold),
                'ema_mode': entry_ema_mode,
                'match_mode': 'ALL' if "同時" in entry_match_mode else 'ANY'
            }

            exit_conds = {
                'stop_loss_pct': stop_loss_pct,
                'trailing_stop_pct': trailing_stop_pct,
                'ma_mode': exit_ma_mode,
                'ma_p': exit_ma_p,
                'ma_cross_pairs': exit_ma_cross_pairs,
                'five_ma_mode': exit_five_ma_mode,
                'kd_mode': exit_kd_mode,
                'macd_mode': exit_macd_mode,
                'vol_mode': exit_vol_mode,
                'rsi_mode': exit_rsi_mode,
                'bb_mode': exit_bb_mode,
                'bias_mode': exit_bias_mode,
                'atr_stop_multiple': float(exit_atr_stop_multiple),
                'obv_mode': exit_obv_mode,
                'cci_mode': exit_cci_mode,
                'adx_mode': exit_adx_mode,
                'adx_threshold': float(exit_adx_threshold),
                'ema_mode': exit_ema_mode,
            }

            df_calc = compute_kline_indicator_frame(
                df_backtest, ma_entry_p=entry_ma_p, ma_exit_p=exit_ma_p,
                entry_ma_cross_pairs=entry_ma_cross_pairs,
                exit_ma_cross_pairs=exit_ma_cross_pairs,
            )
            entry_cross_counts = _count_ma_cross_events(
                df_calc, entry_ma_cross_pairs, "golden"
            )
            exit_cross_counts = _count_ma_cross_events(
                df_calc, exit_ma_cross_pairs, "death"
            )
            df_trades = run_strategy_backtest(
                df_calc, entry_conds, exit_conds, backtest_date_strings,
                risk_reward_ratio=float(bt_rr_multiple) if bt_rr_enabled else None,
            )
            analysis = analyze_indicator_backtest(
                df_calc, df_trades, float(bt_initial_capital), float(bt_commission_pct),
                float(bt_sell_tax_pct), float(bt_slippage_pct), selected_tf, is_tw_stock)

            if check_company_actions:
                _render_company_action_research(
                    selected_stock,df_backtest.index,
                    {"ma_entry_p":entry_ma_p,"ma_exit_p":exit_ma_p,
                     "entry_ma_cross_pairs":entry_ma_cross_pairs,"exit_ma_cross_pairs":exit_ma_cross_pairs},
                    entry_conds,exit_conds,float(bt_rr_multiple) if bt_rr_enabled else None,
                    (float(bt_initial_capital),float(bt_commission_pct),float(bt_sell_tax_pct),float(bt_slippage_pct)),
                    is_tw_stock,custom_timing,
                )

            if check_board_lot:
                _render_board_lot_research(
                    selected_stock, requested_start, requested_end,
                    {"ma_entry_p": entry_ma_p, "ma_exit_p": exit_ma_p,
                     "entry_ma_cross_pairs": entry_ma_cross_pairs, "exit_ma_cross_pairs": exit_ma_cross_pairs},
                    entry_conds, exit_conds, float(bt_rr_multiple) if bt_rr_enabled else None,
                    (float(bt_initial_capital), float(bt_commission_pct), float(bt_sell_tax_pct), float(bt_slippage_pct)),
                    daily_limit_file.getvalue() if daily_limit_file is not None else None,
                    settled_cash=settled_cash, minimum_commission=minimum_commission,
                    check_pauses=check_pauses,
                    public_limits=public_limits,
                    check_dividends=board_dividends,
                    listing_notice_number=listing_notice_number,
                    stock_dividend_content=stock_dividend_file.getvalue() if stock_dividend_file is not None else None,
                )

            if compare_execution:
                st.markdown("#### 自訂策略成交時點比較" if custom_timing else "#### MA5／MA20 成交時點比較")
                try:
                    if custom_timing:
                        next_trades = run_strategy_backtest(
                            df_calc, entry_conds, exit_conds, backtest_date_strings,
                            risk_reward_ratio=float(bt_rr_multiple) if bt_rr_enabled else None, next_open=True,
                        )
                        next_analysis = analyze_indicator_backtest(
                            df_calc,next_trades,float(bt_initial_capital),float(bt_commission_pct),
                            float(bt_sell_tax_pct),float(bt_slippage_pct),selected_tf,is_tw_stock,
                        )
                        if analysis is None or next_analysis is None:
                            raise ValueError("日線收盤價有缺漏，無法完成兩種成交時點比較。")
                        comparison = (("同日收盤",df_trades,analysis["strategy_metrics"]),
                                      ("次日開盤",next_trades,next_analysis["strategy_metrics"]))
                    else:
                        comparison = compare_ma_execution_timing(
                            df_backtest,(bt_initial_capital,bt_commission_pct,bt_sell_tax_pct,bt_slippage_pct),is_tw_stock,
                        )
                except ValueError as error:
                    st.info(str(error))
                else:
                    rows = []
                    for label, trades, metrics in comparison:
                        open_position = (
                            not trades.empty and str(trades["離場觸發原因"].iloc[-1]).startswith("期末未平倉")
                        )
                        rows.append({
                            "成交時點": label,
                            "已平倉筆數": len(trades) - int(open_position),
                            "成本後累積報酬": f"{metrics['cumulative_return']:+.2%}",
                            "最大回撤": f"{metrics['mdd']:.2%}",
                            "期末資產": f"{metrics['ending_value']:,.2f}",
                            "最後一日待成交": trades.attrs.get("unfilled_signal") or "—",
                        })
                    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
                    st.caption("期末仍持有的部位按末日收盤估值，並估算賣出成本。末日訊號缺少下一根開盤時不成交。")
                    if custom_timing and not next_trades.empty:
                        with st.expander("查看次日開盤模式的成交與期末估值"):
                            st.dataframe(next_trades.loc[:,~next_trades.columns.str.startswith("_")],
                                         hide_index=True,width="stretch")

            if df_trades.empty:
                st.info("這段期間沒有買賣訊號；下方仍會顯示策略資金變化，以及直接買進後持有的參考結果。")
                if entry_ma_cross_pairs:
                    cross_count_summary = "、".join(
                        f"MA{fast}/MA{slow}：{count} 次"
                        for fast, slow, count in entry_cross_counts
                    )
                    st.caption(f"所選日期內黃金交叉次數：{cross_count_summary}。交叉只在快線穿越慢線的當根 K 棒成立。")
                    if not any(count for _fast, _slow, count in entry_cross_counts):
                        st.warning("所選日期範圍內沒有出現設定的黃金交叉；可延長回測期間、縮短均線根數，或確認目前 K 線週期。")
                    else:
                        other_entry_enabled = any((
                            entry_ma_mode != "停用", entry_kd_mode != "停用",
                            entry_macd_mode != "停用", entry_vol_mode != "停用",
                            entry_rsi_mode != "停用", entry_bb_mode != "停用",
                            entry_bias_mode != "停用", entry_atr_mode != "停用",
                            entry_obv_mode != "停用", entry_cci_mode != "停用",
                            entry_adx_mode != "停用", entry_ema_mode != "停用",
                            entry_five_ma_mode != "停用",
                        )) or bool(entry_ma_cross_pairs)
                        if entry_conds["match_mode"] == "ALL" and other_entry_enabled:
                            st.warning("期間內有黃金交叉，但買進判定為 ALL，還必須同一根 K 棒符合其他啟用的買進條件。若只想測交叉，請把原均線策略及其他買進條件設為「停用」；若希望任一條件成立就買進，請改成 ANY。")
                if exit_ma_cross_pairs:
                    cross_count_summary = "、".join(
                        f"MA{fast}/MA{slow}：{count} 次"
                        for fast, slow, count in exit_cross_counts
                    )
                    st.caption(f"所選日期內死亡交叉次數：{cross_count_summary}。若沒有任何買進訊號，平倉交叉不會單獨產生交易。")
            else:
                trade_display = df_trades.drop(columns=[
                    "_entry_index", "_exit_index", "_entry_fill_price", "_exit_fill_price"
                ], errors="ignore").rename(columns={
                    "平倉報酬率 (%)": "未扣費用損益率 (%)",
                    "持有K棒數": "持有資料筆數",
                })
                if analysis is not None and not analysis["trade_analysis"].empty:
                    trade_display = trade_display.copy()
                    trade_display["扣除費用後損益 (%)"] = analysis["trade_analysis"]["成本後報酬率 (%)"].round(2).to_numpy()
                st.markdown("#### 逐筆交易結果")
                st.dataframe(trade_display, use_container_width=True, hide_index=True)
                st.caption("每列是一筆買進到賣出的模擬紀錄；損益率已扣除上方設定的交易費用。期末仍持有的股票，以最後收盤價估算。")

            if analysis is None:
                st.warning("價格資料不足或有缺漏，暫時無法計算這段回測結果。")
            else:
                strategy_metrics = analysis["strategy_metrics"]
                benchmark_metrics = analysis["benchmark_metrics"]
                st.markdown("#### 回測結果重點")
                st.caption("以下是依目前設定回看歷史資料的模擬結果，不代表未來表現；「—」表示資料不足或該項目不適用。")

                def show_pct(value, signed=False):
                    if value is None or not np.isfinite(value):
                        return "—"
                    return f"{value:+.2%}" if signed else f"{value:.2%}"

                def show_number(value, digits=2):
                    return "—" if value is None or not np.isfinite(value) else f"{value:.{digits}f}"

                def show_percent_points(value):
                    return "—" if value is None or not np.isfinite(value) else f"{value:+.2f}%"

                backtest_dca_result = None
                try:
                    dca_prices = pd.to_numeric(df_calc["Close"], errors="coerce").dropna()
                    dca_dates = pd.to_datetime(dca_prices.index, errors="coerce")
                    dca_month_count = max(1, int(dca_dates[~dca_dates.isna()].to_period("M").nunique()))
                    dca_monthly_amount = float(bt_initial_capital) / dca_month_count
                    dca_buy_cost = (float(bt_commission_pct) + float(bt_slippage_pct)) / 100.0
                    dca_exit_cost = (float(bt_commission_pct) + float(bt_sell_tax_pct) + float(bt_slippage_pct)) / 100.0
                    backtest_dca_result = simulate_monthly_dca(
                        dca_prices, dca_monthly_amount, commission_rate=dca_buy_cost,
                        exit_cost_rate=dca_exit_cost, deduct_cost_from_contribution=True,
                    )
                except Exception as dca_compare_error:
                    st.caption(f"定期定額參考結果暫時無法計算：{dca_compare_error}")

                metric_row1 = st.columns(4)
                excess_return = strategy_metrics["cumulative_return"] - benchmark_metrics["cumulative_return"]
                metric_row1[0].metric("整段期間損益（已扣費用）", show_pct(strategy_metrics["cumulative_return"], True),
                                      delta=f"比直接持有多 {excess_return:+.2%}" if excess_return >= 0 else f"比直接持有少 {abs(excess_return):.2%}",
                                      help="從回測開始到結束，資金總共增加或減少的比例；已扣除設定的交易費用。")
                metric_row1[1].metric("平均每年報酬", show_pct(strategy_metrics["cagr"], True),
                                      help="把整段期間的資金變化換算成平均每年增減幅度，方便比較不同長度的回測；不是每一年都會有這個報酬。")
                metric_row1[2].metric("從高點算起最大跌幅", show_pct(strategy_metrics["mdd"]),
                                      help="回測期間曾經從資產高點跌到多低。數字越接近零，代表歷史上最深的跌幅越小。")
                metric_row1[3].metric("夏普比率 Sharpe", show_number(strategy_metrics["sharpe"]),
                                      help="把歷史報酬和整體起伏一起衡量，再換算成年化；本頁以 0% 無風險利率估算。數值較高代表過去每承受相同程度起伏時，換到的報酬較多，不保證未來。")
                metric_row2 = st.columns(4)
                metric_row2[0].metric("索提諾比率 Sortino", show_number(strategy_metrics["sortino"]),
                                      help="平均報酬相對於下跌波動的比值並年化；只把低於 0 的報酬視為下行風險，並非虧損機率。")
                metric_row2[1].metric("賺錢交易比例", show_pct(strategy_metrics["win_rate"]),
                                      help="所有交易中，扣除費用後仍賺錢的比例。比例高不一定代表總收益高，還要一起看每次賺多少、賠多少。")
                metric_row2[2].metric("賺賠金額比", show_number(strategy_metrics["profit_factor"]),
                                      help="比較賺錢交易和賠錢交易的金額總和。若數值是 1.5，代表歷史模擬中每賠 1 元，約賺 1.5 元；已扣設定費用。沒有賠錢交易時不顯示。")
                metric_row2[3].metric("持有股票的時間比例", show_pct(strategy_metrics["exposure"]),
                                      help="回測期間有持有股票的時間占全部時間多少；其餘時間策略資金留在現金。")

                st.markdown("#### 回測策略與長期持有、定期定額及網格比較")
                comparison_rows = [
                    {"做法": "依訊號買進或賣出", "整段期間損益(%)": strategy_metrics["cumulative_return"] * 100,
                     "平均每年報酬(%)": strategy_metrics["cagr"] * 100 if strategy_metrics["cagr"] is not None else None,
                     "從高點算起最大跌幅(%)": strategy_metrics["mdd"] * 100,
                     "資金起伏幅度(年化 %)": strategy_metrics["annualized_volatility"] * 100 if strategy_metrics["annualized_volatility"] is not None else None,
                     "夏普比率（0%利率）": strategy_metrics["sharpe"], "結束時資產(元)": strategy_metrics["ending_value"]},
                    {"做法": "一開始買進並持有", "整段期間損益(%)": benchmark_metrics["cumulative_return"] * 100,
                     "平均每年報酬(%)": benchmark_metrics["cagr"] * 100 if benchmark_metrics["cagr"] is not None else None,
                     "從高點算起最大跌幅(%)": benchmark_metrics["mdd"] * 100,
                     "資金起伏幅度(年化 %)": benchmark_metrics["annualized_volatility"] * 100 if benchmark_metrics["annualized_volatility"] is not None else None,
                     "夏普比率（0%利率）": benchmark_metrics["sharpe"], "結束時資產(元)": benchmark_metrics["ending_value"]},
                ]
                if backtest_dca_result is not None:
                    dca_metrics = backtest_dca_result["metrics"]
                    dca_return = dca_metrics["ending_value"] / dca_metrics["total_contributed"] - 1.0 if dca_metrics["total_contributed"] > 0 else None
                    comparison_rows.append({
                        "做法": "每月定期定額（同總投入）",
                        "整段期間損益(%)": dca_return * 100 if dca_return is not None else None,
                        "平均每年報酬(%)": dca_metrics["money_weighted_return"] * 100 if dca_metrics["money_weighted_return"] is not None else None,
                        "從高點算起最大跌幅(%)": dca_metrics["mdd"] * 100,
                        "資金起伏幅度(年化 %)": None,
                         "夏普比率（0%利率）": None,
                        "結束時資產(元)": dca_metrics["ending_value"],
                    })
                if grid_advice_metrics is not None:
                    comparison_rows.append({
                        "做法": "網格（依比較頁設定）",
                        "整段期間損益(%)": grid_advice_metrics["cumulative_return"] * 100,
                        "平均每年報酬(%)": grid_advice_metrics["cagr"] * 100 if grid_advice_metrics.get("cagr") is not None else None,
                        "從高點算起最大跌幅(%)": grid_advice_metrics["mdd"] * 100,
                        "資金起伏幅度(年化 %)": None,
                         "夏普比率（0%利率）": None,
                        "結束時資產(元)": float(bt_initial_capital) * (1.0 + grid_advice_metrics["cumulative_return"]),
                    })
                comparison = pd.DataFrame(comparison_rows)
                comparison_formats = {
                    "整段期間損益(%)": "{:+.2f}%",
                    "平均每年報酬(%)": "{:+.2f}%",
                    "從高點算起最大跌幅(%)": "{:.2f}%",
                    "資金起伏幅度(年化 %)": "{:.2f}%",
                    "夏普比率（0%利率）": "{:.2f}",
                    "結束時資產(元)": "{:,.0f}",
                }
                comparison_formatters = {
                    column: (lambda value, spec=spec: _format_optional_cell(value, spec))
                    for column, spec in comparison_formats.items()
                }
                st.dataframe(comparison.style.format(comparison_formatters, na_rep="—"),
                             use_container_width=True, hide_index=True)
                st.caption("表中年化波動率是報酬起伏幅度，夏普比率是每單位起伏對應的年化報酬參考，CAGR 是整段複利換算成年報酬。策略與買進持有使用相同本金、期間和回測成本。表中結束時資產已計入期末估算賣出成本。定期定額把相同總預算分次投入；其年化報酬按實際投入日期計算，最大跌幅扣除新增投入影響。「網格／持有／定期定額比較」頁另列扣費前市值。跨頁核對時，使用相同標的、資料期間、總預算與費用。股息未計入。")
                if selected_tf in ("1分鐘", "5分鐘", "30分鐘", "60分鐘"):
                    st.info("目前資料是短線週期，涵蓋時間不足以代表長期月扣款；定期定額只在資料涵蓋月份的第一筆價格投入。")
                elif selected_tf in ("1季", "半年", "1年"):
                    st.info("目前資料是季線或更長週期，沒有每個月的價格；定期投入只在有資料的月份執行，並非逐月扣款。")

                if not df_trades.empty and not analysis["trade_analysis"].empty:
                    reason_frame = pd.DataFrame({
                        "離場時觸發的條件": df_trades["離場觸發原因"].to_numpy(),
                        "扣除費用後損益 (%)": analysis["trade_analysis"]["成本後報酬率 (%)"].to_numpy(),
                    })
                    reason_summary = reason_frame.groupby("離場時觸發的條件", dropna=False).agg(
                        交易筆數=("扣除費用後損益 (%)", "size"),
                        賺錢交易比例=("扣除費用後損益 (%)", lambda values: float((values > 0).mean())),
                        每筆平均損益=("扣除費用後損益 (%)", "mean"),
                    ).reset_index()
                    st.markdown("#### 不同離場條件下的交易結果")
                    st.dataframe(reason_summary.style.format({"賺錢交易比例": "{:.1%}", "每筆平均損益": "{:+.2f}%"}),
                                 use_container_width=True, hide_index=True)
                    st.caption("交易筆數是符合該離場條件的次數；賺錢交易比例是扣費後仍賺錢的占比；每筆平均損益是這些交易平均賺或賠的幅度。同一筆交易若同時觸發數個條件，會合併歸類，這只是整理結果，不代表某一條件單獨造成盈虧。")

                st.markdown("#### 費用增加後，結果可能如何變化")
                cost_rows = []
                for scenario_name, multiplier in (("設定成本", 1.0), ("成本提高 50%", 1.5), ("成本加倍", 2.0)):
                    scenario_result = analyze_indicator_backtest(
                        df_calc, df_trades, float(bt_initial_capital),
                        float(bt_commission_pct) * multiplier,
                        float(bt_sell_tax_pct) * multiplier,
                        float(bt_slippage_pct) * multiplier,
                        selected_tf, is_tw_stock)
                    if scenario_result is not None:
                        scenario_metrics = scenario_result["strategy_metrics"]
                        cost_rows.append({
                            "費用假設": scenario_name,
                            "整段期間損益(%)": scenario_metrics["cumulative_return"] * 100,
                            "從高點算起最大跌幅(%)": scenario_metrics["mdd"] * 100,
                            "結束時資產(元)": scenario_metrics["ending_value"],
                        })
                if cost_rows:
                    st.dataframe(pd.DataFrame(cost_rows).style.format({
                        "整段期間損益(%)": "{:+.2f}%", "從高點算起最大跌幅(%)": "{:.2f}%", "結束時資產(元)": "{:,.0f}",
                    }), use_container_width=True, hide_index=True)
                    st.caption("這裡固定使用同一批買賣訊號，只調高手續費、稅費和滑價假設；用來觀察費用變貴時，獲利可能縮水多少。")

                oos_advice_metrics = None
                if len(df_calc) >= 40:
                    split_index = int(len(df_calc) * 0.7)
                    period_rows = []
                    if split_index >= 2 and len(df_calc) - split_index >= 2:
                        if not df_trades.empty and {"_entry_index", "_exit_index"}.issubset(df_trades.columns):
                            in_sample_trades = df_trades[
                                (df_trades["_entry_index"] >= 0) & (df_trades["_exit_index"] < split_index)
                            ].copy()
                            oos_trades = df_trades[
                                (df_trades["_entry_index"] >= split_index) &
                                (df_trades["_exit_index"] < len(df_calc))
                            ].copy()
                        else:
                            in_sample_trades = pd.DataFrame()
                            oos_trades = pd.DataFrame()
                        oos_trades["_entry_index"] = oos_trades.get("_entry_index", pd.Series(dtype=float)) - split_index
                        oos_trades["_exit_index"] = oos_trades.get("_exit_index", pd.Series(dtype=float)) - split_index
                        for period_name, period_data, period_trades in (
                            ("較早的前 70% 資料", df_calc.iloc[:split_index], in_sample_trades),
                            ("較晚的後 30% 資料", df_calc.iloc[split_index:], oos_trades),
                        ):
                            period_result = analyze_indicator_backtest(
                                period_data, period_trades, float(bt_initial_capital),
                                float(bt_commission_pct), float(bt_sell_tax_pct), float(bt_slippage_pct),
                                selected_tf, is_tw_stock)
                            if period_result is not None:
                                period_metrics = period_result["strategy_metrics"]
                                if period_name == "較晚的後 30% 資料":
                                    oos_advice_metrics = period_metrics.copy()
                                period_rows.append({
                                    "期間": period_name,
                                    "整段期間損益(%)": period_metrics["cumulative_return"] * 100,
                                    "平均每年報酬(%)": period_metrics["cagr"] * 100 if period_metrics["cagr"] is not None else None,
                                    "從高點算起最大跌幅(%)": period_metrics["mdd"] * 100,
                                    "交易筆數": period_metrics["trade_count"],
                                    "賺錢交易比例": period_metrics["win_rate"],
                                })
                    if period_rows:
                        st.markdown("#### 較早資料和較晚資料的結果比較")
                        period_formats = {
                            "整段期間損益(%)": "{:+.2f}%",
                            "平均每年報酬(%)": "{:+.2f}%",
                            "從高點算起最大跌幅(%)": "{:.2f}%",
                            "賺錢交易比例": "{:.1%}",
                        }
                        period_formatters = {
                            column: (lambda value, spec=spec: _format_optional_cell(value, spec))
                            for column, spec in period_formats.items()
                        }
                        st.dataframe(pd.DataFrame(period_rows).style.format(period_formatters, na_rep="—"),
                                     use_container_width=True, hide_index=True)
                        st.caption(f"以 {df_calc.index[split_index]:%Y-%m-%d} 分成前後兩段，各段從相同本金重新計算；跨過分界日的交易不列入。表中的損益、最大跌幅、交易筆數和賺錢比例，分別表示整體賺賠、曾經最深跌幅、買賣次數和賺錢交易占比。後段用來看看同一套設定在較晚資料的表現，但設定沒有另外調整，因此不代表未來一定能維持相同結果。")

                dca_advice_metrics = backtest_dca_result["metrics"] if backtest_dca_result is not None else None
                backtest_advice = build_backtest_coach_advice(
                    strategy_metrics, benchmark_metrics, dca_advice_metrics,
                    grid_advice_metrics, oos_advice_metrics,
                )
                condition_label = describe_backtest_conditions(
                    entry_conds, exit_conds,
                    float(bt_rr_multiple) if bt_rr_enabled else None,
                )
                st.markdown("#### 🧭 回測後方向參考")
                st.info(f"**判讀：{backtest_advice['status']}**\n\n" + "\n\n".join(f"- {note}" for note in backtest_advice["notes"]))
                if explanation_style.startswith("生動童趣"):
                    child_backtest_explanations = {
                        "可優先列入觀察": "這套方法在舊資料練習中有些表現不錯，可以繼續觀察；但舊比賽贏過，不保證下一場也贏。",
                        "繼續觀察": "目前有一些線索，但還有問號；先多看幾段資料，不急著照做。",
                        "樣本不足": "練習的買賣次數太少，還看不出這套方法穩不穩。",
                        "暫不建議直接採用": "舊資料裡這套方法有明顯弱點，先不要只靠它決定進出場。",
                    }
                    st.success(
                        "🧩 用生活比喻說："
                        + child_backtest_explanations.get(
                            backtest_advice["status"],
                            "這是舊資料的練習結果，不能保證下一次會一樣。",
                        )
                    )
                st.caption("提示會一起參考交易筆數、賺錢交易比例、賺賠金額比、每筆平均損益、同期比較和較晚期間。40%／55% 勝率、20／30 筆、較晚期間 10 筆及 1.2 賺賠比只是畫面提示門檻，不是保證獲利標準。網格比較沿用另一頁的資金與成本設定；請先確認設定相同。")

                dca_total_return = None
                if dca_advice_metrics and dca_advice_metrics.get("total_contributed", 0) > 0:
                    dca_total_return = (dca_advice_metrics["ending_value"] / dca_advice_metrics["total_contributed"] - 1.0) * 100.0
                grid_total_return_for_advice = grid_advice_metrics["cumulative_return"] * 100.0 if grid_advice_metrics else None
                advice_record = {
                    "ticker": selected_stock,
                    "stock_name": c_name,
                    "condition": condition_label,
                    "timeframe": selected_tf,
                    "period": f"{df_calc.index[0]:%Y-%m-%d}～{df_calc.index[-1]:%Y-%m-%d}",
                    "trade_count": int(strategy_metrics["trade_count"]),
                    "win_rate_pct": strategy_metrics["win_rate"] * 100.0 if strategy_metrics["win_rate"] is not None else None,
                    "total_return_pct": strategy_metrics["cumulative_return"] * 100.0,
                    "profit_factor": strategy_metrics["profit_factor"],
                    "buy_hold_pct": benchmark_metrics["cumulative_return"] * 100.0,
                    "dca_pct": dca_total_return,
                    "grid_pct": grid_total_return_for_advice,
                    "oos_pct": oos_advice_metrics["cumulative_return"] * 100.0 if oos_advice_metrics else None,
                    "status": backtest_advice["status"],
                    "advice": "；".join(backtest_advice["notes"][:2]),
                }
                history_key = (advice_record["ticker"], advice_record["timeframe"], advice_record["period"], advice_record["condition"])
                history = list(st.session_state.get("trader_backtest_history", []))
                history = [item for item in history if (
                    item.get("ticker"), item.get("timeframe"), item.get("period"), item.get("condition")
                ) != history_key]
                history.append(advice_record)
                st.session_state["trader_backtest_history"] = history[-50:]

                st.markdown("#### 資產變化和從高點下跌的幅度")
                equity_fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.06,
                                           row_heights=[0.68, 0.32],
                                           subplot_titles=("扣除費用後的資產變化", "距離過去高點的跌幅"))
                equity_fig.add_trace(go.Scatter(x=analysis["strategy_equity"].index,
                                               y=analysis["strategy_equity"].values,
                                               name="依訊號買賣", line=dict(color="#2E86DE", width=2)), row=1, col=1)
                equity_fig.add_trace(go.Scatter(x=analysis["benchmark_equity"].index,
                                               y=analysis["benchmark_equity"].values,
                                               name="直接買進並持有", line=dict(color="#7F8C8D", width=1.5)), row=1, col=1)
                if backtest_dca_result is not None:
                    equity_fig.add_trace(go.Scatter(
                        x=backtest_dca_result["history"].index,
                        y=backtest_dca_result["history"]["portfolio_value"].values,
                        name="每月定期定額", line=dict(color="#4C78A8", width=1.5, dash="dot")), row=1, col=1)
                equity_fig.add_trace(go.Scatter(x=analysis["strategy_drawdown"].index,
                                               y=analysis["strategy_drawdown"].values * 100,
                                               name="低於過去高點的幅度", fill="tozeroy",
                                               line=dict(color="#E74C3C", width=1.5)), row=2, col=1)
                equity_fig.update_yaxes(title_text="資產金額（元）", row=1, col=1)
                equity_fig.update_yaxes(title_text="比過去高點低（%）", ticksuffix="%", row=2, col=1)
                equity_fig.update_layout(height=560, hovermode="x unified", legend=dict(orientation="h", y=1.08),
                                         margin=dict(l=20, r=20, t=65, b=20))
                st.plotly_chart(equity_fig, use_container_width=True, config={"responsive": True})
                st.caption("上圖比較策略資產和直接買進持有的資產變化；下圖顯示策略資產比之前最高點低多少，越往下代表當時跌得越深。")

                period_returns = analysis["period_returns"].dropna()
                if not period_returns.empty:
                    period_frame = period_returns.rename("期間報酬").to_frame()
                    period_frame["年度"] = period_frame.index.year
                    period_type = analysis["period_type"]
                    if period_type == "quarter":
                        period_frame["期間"] = period_frame.index.quarter
                        period_axis = [f"{period}季" for period in range(1, analysis["period_count"] + 1)]
                    elif period_type == "half_year":
                        period_frame["期間"] = (period_frame.index.month - 1) // 6 + 1
                        period_axis = ["上半年", "下半年"]
                    elif period_type == "year":
                        period_frame["期間"] = 1
                        period_axis = ["年度"]
                    else:
                        period_frame["期間"] = period_frame.index.month
                        period_axis = [f"{period}月" for period in range(1, analysis["period_count"] + 1)]
                    monthly_pivot = period_frame.pivot(index="年度", columns="期間", values="期間報酬").reindex(columns=range(1, analysis["period_count"] + 1))
                    st.markdown(f"#### 每期報酬顏色表（{analysis['period_label']}）")
                    heatmap = go.Figure(go.Heatmap(
                        z=monthly_pivot.to_numpy() * 100,
                        x=period_axis,
                        y=[str(year) for year in monthly_pivot.index],
                        colorscale="RdYlGn", zmid=0,
                        colorbar=dict(title="報酬 %"),
                        hovertemplate="%{y} %{x}<br>報酬 %{z:+.2f}%<extra></extra>",
                    ))
                    heatmap.update_layout(height=max(250, 48 * len(monthly_pivot) + 100),
                                          margin=dict(l=20, r=20, t=20, b=20))
                    st.plotly_chart(heatmap, use_container_width=True, config={"responsive": True})
                    st.caption("每格代表該月、該季、該半年或該年度的資產變化；綠色表示上漲，紅色表示下跌，顏色越深代表幅度越大。沒有顏色表示該期沒有資料。")

                st.caption(
                    f"交易筆數 {strategy_metrics['trade_count']}；每筆平均損益 {show_percent_points(strategy_metrics['expectancy_pct'])}；"
                    f"平均賺錢幅度 {show_percent_points(strategy_metrics['average_win_pct'])}；平均賠錢幅度 {show_percent_points(strategy_metrics['average_loss_pct'])}；"
                    f"平均賺賠幅度比 {show_number(strategy_metrics['payoff_ratio'])}；最多連續賠錢 {strategy_metrics['longest_loss_streak']} 筆；"
                    f"最長未回到先前高點的時間 {strategy_metrics['longest_drawdown_bars']} 根走勢資料。"
                )
                if strategy_metrics["cagr"] is None:
                    st.info("回測時間跨度或有效資料筆數不足，為避免年化數字失真，平均每年報酬和報酬起伏參考數值暫不顯示。")
                st.caption(
                    "模擬假設所有本金可投入且可買零碎股；指標訊號以收盤資料確認並假設同一根收盤價成交，屬理想化假設，實際下單價可能不同。啟用風險報酬停利時，停損／停利以當根最高價、最低價判斷並以觸發價成交；若開盤跳空越過觸發價，按開盤價估算。"
                    "同一根 K 棒同時碰到停損與停利時，採較保守的停損先出；日線無法還原當日價格先後。直接買進持有使用相同價格資料，沒有另外估算股息。"
                )
