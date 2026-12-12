"""Render an isolated historical fill journal with source and date evidence."""

import pandas as pd
import streamlit as st

from .hedge_grid_history import grid_price_source


SLEEVES = {"main":"主策略","basket":"組合持有","hedge":"對沖部位"}


def render_grid_fill_log(result, names, history, *, key):
    paths = {path.strategy:path for path in result.paths}
    chosen = st.selectbox("研究策略",tuple(paths),format_func=names.get,key=f"{key}_strategy")
    path = paths[chosen]
    st.caption(f"歷史回測成交 · {history['currency']} · 比較規則 {result.version} · "
               f"樣本外 {result.sessions[0]:%Y-%m-%d} 至 {result.sessions[-1]:%Y-%m-%d}")
    if not path.fills:
        st.info("所選策略在這段樣本外期間沒有模擬成交。")
        return
    dates = history["verified_exchange_gaps"]
    rows = [{
        "交易日":fill.session.date().isoformat(),
        "訊號日":fill.signal_session.date().isoformat() if fill.signal_session is not None else None,
        "標的":fill.symbol, "部位":SLEEVES[fill.sleeve], "方向":"買進" if fill.quantity > 0 else "賣出",
        "股數":str(abs(fill.quantity)), "收盤價":str(fill.price), "模擬成交成本":str(fill.cost),
        "價格來源":grid_price_source(fill.symbol, fill.session, dates),
    } for fill in path.fills]
    frame = pd.DataFrame(rows)
    st.caption("首次建倉依事前設定。後續依訊號日的資料，在下一收盤模擬成交。")
    st.dataframe(frame,hide_index=True,width="stretch",height=360)
    st.download_button("下載模擬成交 CSV",frame.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"grid-research-{chosen}-fills.csv",mime="text/csv",key=f"{key}_download")
