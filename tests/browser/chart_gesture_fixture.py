from pathlib import Path

import pandas as pd
import streamlit as st

from zhengxu.chart_view import render_chart

st.set_page_config(layout="wide", initial_sidebar_state="collapsed")
st.markdown("<style>" + (Path.cwd() / "assets/zhengxu.css").read_text() + "</style>", unsafe_allow_html=True)
st.title("K 線手勢測試")
idx = pd.bdate_range(end="2026-12-16", periods=70)
values = [280 + (i % 20 - 10) * .35 for i in range(len(idx))]
frame = pd.DataFrame({"Open":values,"Close":[*values[:-1],280],
                      "High":[v+1 for v in values],"Low":[v-1 for v in values],
                      "Volume":[80_000_000+(i%11)*100_000 for i in range(len(idx))]},index=idx)
frame.attrs["quote_caption"]="測試日線 · 2026-12-16"
render_chart({"id":1},"長榮",0.,idx.strftime("%Y-%m-%d").tolist(),frame,
             [{"period":p,"color":"#38BDF8"} for p in [5,10,20,30,60]],[],[],
             "2603.TW","1日",1.0)
st.markdown('<div style="height:300px"></div>',unsafe_allow_html=True)
