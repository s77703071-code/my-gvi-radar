"""Keep the label, value and its observation source together."""
import streamlit as st


def render_stock_quote_card(symbol, price, detail, *, currency=None, delta=None, slot="chart"):
    unit = {"TWD": "新台幣", "USD": "美元"}.get(currency, currency or "")
    value = f"{price:,.2f}" + (f" {unit}" if unit else "")
    # The chart and its diagnosis tab are both rendered in one Streamlit run.
    # Their DOM keys must remain distinct even when the symbol is identical.
    prefix = "stock_quote_" if slot == "chart" else f"stock_quote_{slot}_"
    with st.container(key=prefix + symbol.replace(".", "_")):
        st.metric("最新 K 棒價格", value, delta=delta,
                  help="這是圖表最後一根可用 K 棒的價格，不是獨立的官方收盤或即時報價。")
        st.caption(f"{symbol} 個股行情｜{detail}" if detail
                   else f"{symbol}｜本次行情來源或資料時間未核對。")
