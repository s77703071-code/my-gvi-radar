from pathlib import Path
import pandas as pd
import streamlit as st
from zhengxu.chart_view import render_chart
from zhengxu.workbench import _render_workbench_header
import zhengxu.workbench as workbench

st.set_page_config(layout="wide", initial_sidebar_state="expanded")
theme = (Path(__file__).resolve().parents[2] / "assets" / "zhengxu.css").read_text(encoding="utf-8")
st.markdown(f"<style>{theme}</style>", unsafe_allow_html=True)
st.sidebar.code("a" * 64, language=None, wrap_lines=True)
def markets(*_, **__):
    st.metric("加權指數", "30,000")
workbench._render_market_overview = markets
_render_workbench_header()
symbol = st.session_state.get("selected_stock_input", "2603.TW")
name = "富喬" if symbol=="1815.TWO" else "長榮"
price = 97.0 if symbol=="1815.TWO" else 280.0
idx = pd.bdate_range(end="2026-12-16", periods=60)
series = [price + ((x%20)-10) * .35 for x in range(len(idx))]
frame = pd.DataFrame({"Open":series,"Close":[*series[:-1],price],
                      "High":[v+1 for v in series],"Low":[v-1 for v in series],
                      "Volume":[150+(x%11) for x in range(len(idx))]},index=idx)
frame.attrs["quote_caption"] = "Yahoo Finance 日線 · 資料日 2026-12-16"
render_chart({"id":1},name,0.,idx.strftime("%Y-%m-%d").tolist(),frame,[],[],[],symbol,"1日",1.0)
