"""Signed-in paper account, scoped balances and retry-safe mock trades."""

from decimal import Decimal
from uuid import uuid4

import streamlit as st

from .discipline_view import render_discipline

from .asset_state import ledger_number
from .foundation import AccountScope, ServiceReadError, failure_message
from .simulation_api import PaperTradeRejection, open_paper, place_paper_trade, read_paper, read_paper_quotes


PAPER_STATE = "workbench_paper_account"


def _submit_trade(account, state, place_trade):
    try:
        receipt = place_trade(account, state["pending"])
    except PaperTradeRejection as error:
        state["pending"] = None
        state["notice"] = ("warning", str(error))
    except (ServiceReadError, RuntimeError) as error:
        state["notice"] = ("warning", failure_message(error, "目前無法確認結果。重試會沿用同一筆交易識別。"))
    else:
        state["pending"] = None
        state["notice"] = ("success", f"已記錄模擬成交 · {receipt['symbol']} · {receipt['shares']:,} 股")
    st.rerun()


def _render_balance(ledger, quotes, trading_day):
    cash, initial, credit = (ledger_number(ledger.get(name)) for name in ("cash", "initial_capital", "reward_capital"))
    quote_by_symbol = {quote["symbol"]: ledger_number(quote["price"]) for quote in quotes}
    priced, missing = [], []
    for position in ledger["positions"]:
        symbol = position["symbol"]
        price = quote_by_symbol.get(symbol)
        if price is None:
            missing.append(symbol)
        else:
            priced.append(price * position["shares"])
    equity = None if cash is None or missing else cash + sum(priced, Decimal(0))
    gain = None if equity is None or initial is None or credit is None else equity - initial - credit
    for column, label, value in zip(st.columns(4),
        ("現金餘額", "獎勵本金", "模擬資產", "投資損益（扣除注資）"), (cash, credit, equity, gain)
    ):
        column.metric(label, f"NT$ {value:,.2f}" if value is not None else "待核對")
    if missing:
        st.info(f"{trading_day} 缺少可核對價位：{', '.join(missing)}。")


def _read_market(account):
    try:
        return read_paper_quotes(account)
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前取不到可供模擬的正式收盤價。"))
        return None


def _render_quote_table(market):
    rate_fields = ("commission_rate", "sell_tax_rate", "slippage_rate")
    rows = []
    for quote in market["quotes"]:
        rates = {field: ledger_number(quote.get(field)) for field in rate_fields}
        rows.append({
            **quote,
            **{field: f"{(rate * 100).normalize():f}%" if rate is not None else "待核對"
               for field, rate in rates.items()},
        })
    st.caption(f"模擬成交日 {market['trading_day']}。成本依標的設定。")
    st.dataframe(rows, hide_index=True, width="stretch", column_config={
        "symbol": "代碼", "price": "正式收盤價", "source": "來源", "observed_at": "資料取得時間",
        "commission_rate": "手續費率", "sell_tax_rate": "交易稅率", "slippage_rate": "滑價率",
    })


def render_paper(account):
    st.title("常駐模擬交易")
    render_discipline("simulation")
    st.caption("以獨立的台幣虛擬本金試行。成交使用已驗證的當日正式收盤價與設定成本。")
    owner = AccountScope.from_session(account)
    state = st.session_state.get(PAPER_STATE)
    if state is None or state["owner"] != owner:
        state = {"owner": owner, "account_id": None, "pending": None}
        st.session_state[PAPER_STATE] = state
    if state["account_id"] is None:
        preview, book = st.columns(2)
        if preview.button("查看當日行情與成本"):
            market = _read_market(account)
            if market is not None:
                if market["quotes"]:
                    _render_quote_table(market)
                else:
                    st.info("目前沒有符合試行條件的當日正式收盤價。")
        if book.button("開啟我的模擬帳本"):
            try:
                state["account_id"] = open_paper(account)
            except (ServiceReadError, RuntimeError) as error:
                st.warning(failure_message(error, "目前無法開啟常駐模擬試行。"))
            else:
                st.rerun()
        return

    notice = state.pop("notice", None)
    if notice:
        (st.success if notice[0] == "success" else st.warning)(notice[1])
    if state["pending"]:
        pending = state["pending"]
        st.warning(f"待確認委託 · {pending['p_symbol']} · {pending['p_shares']:,} 股")
        if st.button("重試相同委託"):
            _submit_trade(account, state, place_paper_trade)

    try:
        ledger = read_paper(account, state["account_id"])
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法讀取模擬帳本。"))
        return
    market = _read_market(account)
    quotes, trading_day = (market["quotes"], market["trading_day"]) if market is not None else ([], "當日")
    _render_balance(ledger, quotes, trading_day)

    order, holdings, audit = st.tabs(("模擬委託", "持倉", "近期成交"))
    with order:
        if market is not None and not quotes:
            st.info("目前沒有符合試行條件的當日正式收盤價。")
        elif quotes and not state["pending"]:
            _render_quote_table(market)
            with st.form("paper_simulated_order"):
                stock, side, size = st.columns(3)
                symbol = stock.selectbox("標的", tuple(quote["symbol"] for quote in quotes))
                action = side.selectbox("方向", ("buy", "sell"), format_func={"buy": "買進", "sell": "賣出"}.get)
                shares = size.number_input("股數", min_value=1, max_value=1_000_000, value=1, step=1)
                submitted = st.form_submit_button("送出模擬委託")
            if submitted:
                state["pending"] = {"p_account": state["account_id"], "p_operation": str(uuid4()),
                                    "p_symbol": symbol, "p_side": action, "p_shares": shares, "p_expected_day": trading_day}
                _submit_trade(account, state, place_paper_trade)
    with holdings:
        if ledger["positions"]:
            st.dataframe(ledger["positions"], hide_index=True, width="stretch",
                         column_config={"symbol": "代碼", "shares": "股數"})
        else:
            st.info("目前沒有模擬持倉。")
    with audit:
        if ledger["recent_fills"]:
            columns = ("trading_day", "symbol", "side", "shares", "execution_price", "commission", "tax", "source")
            rows = [{key: str(fill.get(key, "")) for key in columns} for fill in ledger["recent_fills"]]
            st.dataframe(rows, hide_index=True, width="stretch", column_config={
                "trading_day": "成交日", "symbol": "代碼", "side": "方向", "shares": "股數",
                "execution_price": "成交價", "commission": "手續費", "tax": "交易稅", "source": "行情來源",
            })
        else:
            st.info("尚無模擬成交。")
