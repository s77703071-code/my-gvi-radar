"""Render an isolated historical fill journal with source and date evidence."""

import pandas as pd
import streamlit as st

from .hedge_grid_history import grid_price_source


SLEEVES = {"main":"主策略","basket":"組合持有","hedge":"對沖部位"}


def render_grid_fill_log(result, names, history, *, key, after=None, default_strategy=None):
    paths = {path.strategy:path for path in result.paths}
    strategies = tuple(paths)
    default_index = strategies.index(default_strategy) if default_strategy in paths else 0
    chosen = st.selectbox("研究策略",strategies,index=default_index,format_func=names.get,key=f"{key}_strategy")
    cutoff = pd.Timestamp(after) if after is not None else None
    sessions = result.sessions if cutoff is None else result.sessions[result.sessions > cutoff]
    if sessions.empty:
        st.info("沒有新增交易日。")
        return
    fills = [fill for fill in paths[chosen].fills if cutoff is None or fill.session > cutoff]
    window = "樣本外" if cutoff is None else "續查"
    title = "歷史回測成交" if cutoff is None else "續查模擬成交"
    st.caption(f"{title} · {history['currency']} · 比較規則 {result.version} · "
               f"{window} {sessions[0]:%Y-%m-%d} 至 {sessions[-1]:%Y-%m-%d}")
    if not fills:
        st.info(f"所選策略在這段{window}期間沒有模擬成交。")
        return
    dates = history["verified_exchange_gaps"]
    rows = [{
        "交易日":fill.session.date().isoformat(),
        "訊號日":fill.signal_session.date().isoformat() if fill.signal_session is not None else None,
        "標的":fill.symbol, "部位":SLEEVES[fill.sleeve], "方向":"買進" if fill.quantity > 0 else "賣出",
        "股數":str(abs(fill.quantity)), "收盤價":str(fill.price), "模擬成交成本":str(fill.cost),
        "價格來源":grid_price_source(fill.symbol, fill.session, dates),
    } for fill in fills]
    frame = pd.DataFrame(rows)
    if cutoff is None:
        st.caption("首次建倉依事前設定。後續依訊號日的資料，在下一收盤模擬成交。")
    else:
        st.caption(f"新增成交 {len(fills):,} 筆 · 模擬成交成本 {sum(fill.cost for fill in fills):,.2f} {history['currency']}")
    st.dataframe(frame,hide_index=True,width="stretch",height=360)
    suffix = "follow-up-fills" if cutoff is not None else "fills"
    st.download_button("下載模擬成交 CSV",frame.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"grid-research-{chosen}-{suffix}.csv",mime="text/csv",key=f"{key}_download")
