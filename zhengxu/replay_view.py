"""Signed-in, isolated historical replay training."""

from base64 import b64encode
from datetime import date, timedelta
from decimal import Decimal

import plotly.graph_objects as go
import streamlit as st

from .replay import ReplayBar, ReplayRules, ReplayState, ShortRules
from .replay_data import BORROW_COLUMNS, MAX_CSV_BYTES, read_replay_borrow_csv, read_replay_csv, replay_journal
from .replay_journal_view import save_replay_snapshot
from .foundation import ServiceReadError, failure_message, feature_enabled
from .research_workflow import research_symbol
from .taiwan_cash_distributions import read_twse_cash_distributions
from .taiwan_short_status import STOCK, read_twse_replay_short_status, read_twse_short_status
from .tpex_short_status import OTC_STOCK, read_tpex_short_status, read_tpex_trading_status, tpex_trading_change_report


REPLAY_KEY = "workbench_replay_state"
REPLAY_SOURCE_KEY = "workbench_replay_source"
DEMO_CLOSES = ("100", "102", "104", "101", "98", "99", "102", "105", "104", "107")


def _demo_candles():
    candles = []
    for index, value in enumerate(DEMO_CLOSES):
        close = Decimal(value)
        open_price = Decimal(DEMO_CLOSES[max(0, index - 1)])
        day = date(2025, 1, 6) + timedelta(days=index + 2 * (index // 5))
        candles.append(ReplayBar(day, open_price, max(open_price, close) + 1,
                                 min(open_price, close) - 1, close))
    return candles


def _start_replay(scope):
    use_csv = st.radio("日 K 資料", ("固定教學資料", "匯入 CSV"), horizontal=True,
                       key="workbench_replay_input_mode") == "匯入 CSV"
    teach_shorts = not use_csv and st.checkbox("啟用做空練習", key="workbench_replay_short")
    borrow_shorts = use_csv and feature_enabled("GVI_REPLAY_TWSE_BORROW") and st.checkbox(
        "以歷史券源資料重播上市股票借券賣出",key="workbench_replay_borrow",
    )
    with st.form("replay_start"):
        source, symbol, currency = "固定教學資料", "教學標的", "TWD"
        if use_csv:
            uploaded = st.file_uploader("日 K CSV", type=["csv"],
                                        help="UTF-8，欄位依序為 date,open,high,low,close。")
            identity, currency_column, provenance = st.columns(3)
            symbol = identity.text_input("股票代碼", max_chars=24)
            currency = currency_column.selectbox("幣別", ("TWD", "USD"))
            source = provenance.text_input("資料來源或匯出批次", max_chars=100)
        capital = st.number_input("重播本金（原幣）", min_value=1, value=10000, max_value=1_000_000_000)
        fee, tax, slip = st.columns(3)
        commission_pct = fee.number_input("單邊手續費（%）", min_value=0.0, max_value=99.0,
                                           value=0.0 if use_csv else 0.1425, format="%.4f", step=0.01)
        tax_pct = tax.number_input("賣出交易稅（%）", min_value=0.0, max_value=99.0,
                                    value=0.0 if use_csv else 0.3, step=0.01)
        slip_pct = slip.number_input("單邊滑價（%）", min_value=0.0, max_value=99.0,
                                      value=0.0 if use_csv else 0.05, step=0.01)
        if use_csv:
            st.caption("匯入資料請核對幣別及成本。成本可設為零，結果沿用你的設定。")
            if not borrow_shorts:
                st.caption("日 K CSV 缺少借券與放空資格資料，匯入模式只開放多頭重播。")
        borrow_file = None
        if borrow_shorts:
            borrow_file = st.file_uploader(
                "歷史券源 CSV",type=["csv"],key="workbench_replay_borrow_csv",
                help="UTF-8 欄位依序為 " + ", ".join(BORROW_COLUMNS)
                + "。請填可核對的券商歷史資料、含時區的盤前時間及股數。無平盤參考價時該欄留空。",
            )
            st.caption("借券賣出採整張。以開倉時的年化券費按持有日數試算，回補依先借先還。"
                       "持有部位時會核對純現金股息。遇配股或其他無法核對的權益，重播暫停。")
        short_inputs = None
        if teach_shorts or borrow_shorts:
            if teach_shorts:
                st.caption("教學標的可練習做空。保證金與借券費依下列訓練參數計算。")
            margin, maintenance, exposure = st.columns(3)
            initial_pct = margin.number_input("初始保證金（%）", min_value=1, max_value=100, value=60)
            maintenance_pct = maintenance.number_input("維持保證金（%）", min_value=1, max_value=100, value=30)
            exposure_pct = exposure.number_input("空單曝險上限（權益 %）", min_value=1, max_value=500, value=100)
            stop, borrow = st.columns(2)
            stop_pct = stop.number_input("空單停損漲幅（%）", min_value=1, max_value=100, value=8)
            borrow_pct = borrow.number_input("年化借券費（%）", min_value=0.0, max_value=99.0, value=3.0) if teach_shorts else 0
            short_inputs = (initial_pct, maintenance_pct, exposure_pct, stop_pct, borrow_pct)
        start = st.form_submit_button("開始重播")
        if start:
            try:
                if use_csv:
                    if uploaded is None or uploaded.size > MAX_CSV_BYTES:
                        raise ValueError("請上傳大小不超過 1 MB 的日 K CSV。")
                    symbol = research_symbol(symbol)
                    dataset = read_replay_csv(uploaded.getvalue(), source)
                    candles, source = dataset.bars, f"自行匯入 · {dataset.name}"
                else:
                    candles = _demo_candles()
                rates = (commission_pct, tax_pct, slip_pct)
                short = ShortRules(*(Decimal(str(pct)) / 100 for pct in short_inputs)) if short_inputs else None
                rules = ReplayRules(*(Decimal(str(pct)) / 100 for pct in rates), short=short)
                quotes = None
                if borrow_shorts:
                    if borrow_file is None or borrow_file.size>MAX_CSV_BYTES:
                        raise ValueError("請上傳大小不超過 1 MB 的券源 CSV。")
                    quotes = read_replay_borrow_csv(borrow_file.getvalue(),symbol)
                replay = ReplayState.start(scope,symbol,currency,capital,rules,candles,borrow_quotes=quotes)
            except ValueError as error:
                st.warning(str(error))
            else:
                st.session_state[REPLAY_KEY] = replay
                st.session_state[REPLAY_SOURCE_KEY] = source
                st.rerun()


def _render_short_status(state, *, market="證交所", read_status=None):
    day = state.visible_candles[-1].day
    read_status = read_status or read_twse_short_status
    with st.expander("查核目前重播日的放空限制"):
        st.caption(f"{market}報表提供當日公開交易限制。券源、費率及個別借券資格仍需由券商確認。")
        if st.button(f"查閱{market}報表",key=f"replay_short_status_{state.replay_id.hex}"):
            try:
                status = read_status(state.symbol,day)
            except ValueError as error:
                st.warning(str(error))
            else:
                st.markdown(f"[{status.day} {market}報表]({status.source})")
                if status.listed:
                    for label, description in (
                        ("融券賣出", "暫停" if status.margin_suspended else "報表未標記暫停"),
                        ("借券賣出", "暫停" if status.borrow_sale_suspended else "報表未標記暫停"),
                        ("平盤下融券或借券賣出", "有限制" if status.below_reference_restricted else "報表未標記限制"),
                    ):
                        st.text(f"{label} · {description}")
                else:
                    st.info("這個標的未列在當日名單，無法由此確認交易限制。")
            if market=="櫃買中心":
                _render_tpex_trading_status(state.symbol,day)


def _render_tpex_trading_status(symbol, day):
    try:
        status = read_tpex_trading_status(symbol,day)
    except ValueError:
        st.warning("暫時無法核對該日的上櫃交易狀態。")
    else:
        categories = [label for label,flag in (("變更交易",status.changed),("分盤交易",status.periodic),
                        ("管理股票",status.managed),("停止交易",status.stopped)) if flag]
        if categories:
            st.warning("當日上櫃交易狀態 · " + "、".join(categories))
        else:
            st.caption("當日變更交易報表未列這個標的。")
        st.markdown(f"[{day} 櫃買中心變更交易報表]({status.source})")
    st.markdown(f"[櫃買中心當日臨時變更交易公告]({tpex_trading_change_report(day)})")


def _advance_replay(state):
    distributions = None
    if state.next_distribution_window:
        with st.spinner("正在核對下一段的現金除息資料…"):
            distributions = read_twse_cash_distributions(state.symbol,*state.next_distribution_window)
    status = None
    market_day = state.next_short_check_day
    if market_day is not None:
        try:
            status = read_twse_replay_short_status(state.symbol,market_day)
        except ValueError:
            pass
    return state.advance(short_status=status,cash_distributions=distributions)


def render_replay(scope, account=None):
    st.title("歷史重播訓練")
    st.caption("每次推進一根日 K，委託於下一根開盤試算。虛擬資金只用於本次重播。")
    state = st.session_state.get(REPLAY_KEY)
    if state is not None and state.owner != scope:
        st.session_state.pop(REPLAY_KEY)
        st.session_state.pop(REPLAY_SOURCE_KEY, None)
        state = None
    if state is None:
        _start_replay(scope)
        return

    source = st.session_state.get(REPLAY_SOURCE_KEY, "來源未記錄")
    st.text(f"{state.symbol} · {source} · {state.currency}")
    st.caption("重播進度保留在本次登入。可下載截至目前的日誌。")

    date_label, cash, shares, equity = st.columns(4)
    date_label.metric("重播日期", state.visible_candles[-1].day.isoformat())
    cash.metric(f"虛擬現金餘額（{state.currency}）", f"{state.cash:,.2f}")
    shares.metric("淨持有股數", state.shares)
    equity.metric(f"虛擬資產（{state.currency}）", f"{state.equity:,.2f}")
    candles = state.visible_candles
    chart = go.Figure(go.Candlestick(
        x=[bar.day for bar in candles], open=[float(bar.open) for bar in candles],
        high=[float(bar.high) for bar in candles], low=[float(bar.low) for bar in candles],
        close=[float(bar.close) for bar in candles], name=state.symbol,
    ))
    chart.update_layout(height=320, xaxis_rangeslider_visible=False, margin=dict(l=12, r=12, t=12, b=12))
    st.plotly_chart(chart, key="replay_visible_chart")
    if (feature_enabled("GVI_REPLAY_TWSE_SHORT_STATUS") and state.currency=="TWD"
            and STOCK.fullmatch(state.symbol)):
        _render_short_status(state)
    if (feature_enabled("GVI_REPLAY_TPEX_SHORT_STATUS") and state.currency=="TWD"
            and OTC_STOCK.fullmatch(state.symbol)):
        _render_short_status(state,market="櫃買中心",read_status=read_tpex_short_status)
    if state.shares < 0 and state.rules.short:
        required = state.short_exposure * state.rules.short.maintenance_margin
        st.caption(f"空單市值 {state.currency} {state.short_exposure:,.2f}。"
                   f"維持保證金所需權益 {state.currency} {required:,.2f}。"
                   "賣空所得已計入現金餘額，虛擬資產已扣除空單負債。")

    if state.completed:
        st.success(f"已完成重播。扣除交易成本後，資產增減 {state.currency} {state.equity - state.initial_capital:+,.2f}。")
        if state.terminal_alert:
            st.warning(f"{state.terminal_alert}。重播到期，沒有下一根日 K 可以執行回補。")
    elif state.pending is not None:
        st.info(f"等待下一根開盤處理 · {state.pending.side.value} {state.pending.quantity} 股")
        if state.pending.forced:
            st.warning(state.pending.reason)
    else:
        with st.form("replay_order"):
            direction, quantity = st.columns(2)
            side = direction.radio("方向", state.allowed_sides, format_func=lambda item: item.value, horizontal=True)
            shares = quantity.number_input("委託股數", min_value=1, value=1, step=1, max_value=1_000_000_000)
            reason = st.text_input("委託理由（選填）", max_chars=300)
            queue = st.form_submit_button("送出模擬委託")
        if queue:
            try:
                st.session_state[REPLAY_KEY] = state.queue(side, shares, reason)
            except ValueError as error:
                st.warning(str(error))
            else:
                st.rerun()
    if st.button("推進下一根 K 線", disabled=state.completed, key="replay_advance"):
        try:
            advanced = _advance_replay(state)
        except ValueError:
            st.warning("下一段的股息或其他權益目前無法核對。可重試查詢，重播仍停在目前日期。")
        else:
            st.session_state[REPLAY_KEY] = advanced
            st.rerun()
    if state.activity:
        st.dataframe([{
            "委託日": event.order.submitted_on,
            "處理日": event.processed_on,
            "方向": event.order.side.value,
            "股數": event.order.quantity,
            "試算成交價": float(event.price) if event.price is not None else None,
            "手續費": float(event.fees) if event.fees is not None else None,
            "交易稅": float(event.tax) if event.tax is not None else None,
            "狀態": event.rejection or "已試算成交",
            "委託理由": event.order.reason,
        } for event in state.activity], hide_index=True, width="stretch")
    with st.expander("重播日誌與檢討"):
        if state.cash_distributions:
            st.caption("依除息前部位計算。空單於除息日保留補償款，多頭股息計入資產但不納入可用現金。")
            st.markdown("[證交所除權除息計算結果表](https://www.twse.com.tw/zh/announcement/ex-right/twt49u.html)")
            st.dataframe([{
                "除息日": item.day, "除息前有號股數": item.shares,
                "每股金額（TWD）": format(item.per_share,"f"),
                "應收或補償（TWD）": format(item.amount,"f"),
            } for item in state.cash_distributions], hide_index=True, width="stretch")
        if state.borrow_checks:
            st.dataframe([{
                "成交查核日": check.day, "擬賣出股數": check.requested_shares,
                "券源股數": check.quote.max_new_shares if check.quote else None,
                "市場賣出上限": check.exchange.market_limit.shares
                if check.exchange and check.exchange.market_limit else None,
                "券源": check.quote.source if check.quote else "缺資料",
                "結果": "成交" if check.accepted else "拒絕",
            } for check in state.borrow_checks], hide_index=True, width="stretch")
        if state.borrow_charges:
            st.dataframe([{
                "起日": charge.from_day, "迄日": charge.through_day, "借券費": float(charge.amount),
            } for charge in state.borrow_charges], hide_index=True, width="stretch")
        review = st.text_area("本次檢討", max_chars=1000, key=f"workbench_replay_review_{state.replay_id.hex}")
        document = replay_journal(state, source, review)
        journal = b64encode(document).decode("ascii")
        link = (f'<a href="data:application/json;base64,{journal}" '
                f'download="replay-{state.replay_id.hex}.json">下載目前日誌（JSON）</a>')
        st.iframe(link, height=40, alt="下載重播日誌")
        if (account and scope.cloud_id and feature_enabled("GVI_REPLAY_JOURNAL")
                and st.button("保存目前重播至雲端日誌",key="workbench_save_replay_journal")):
            try:
                save_replay_snapshot(account,document)
            except ValueError as error:
                st.warning(str(error))
            except (ServiceReadError,RuntimeError) as error:
                st.warning(failure_message(error,"目前無法確認保存。相同紀錄可直接重試。"))
            else:
                st.success("已保存，可到交易與研究日誌查閱。")
        clear = st.checkbox("結束並清除這次重播進度", key=f"workbench_replay_clear_{state.replay_id.hex}")
        if st.button("開始另一場重播", disabled=not clear):
            st.session_state.pop(REPLAY_KEY)
            st.session_state.pop(REPLAY_SOURCE_KEY, None)
            st.rerun()
