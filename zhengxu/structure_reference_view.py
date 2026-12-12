"""Manual structure annotations on the shared chart workspace."""

from hashlib import sha256

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .chart_view import daily_candlestick, render_chart_workspace
from .foundation import AccountScope, failure_message
from .structure_bars import LEVELS, read_structure_bars
from .structure_events import KINDS, available_structure_events, record_manual_structure
from .structure_snapshot import decode_structure_snapshot, encode_structure_snapshot


STATE_KEY = "workbench_structure_reference"
INTERVAL_NAMES = {"15m":"15 分 K","60m":"60 分 K","1d":"日 K","1w":"週 K","1mo":"月 K"}
COLORS = {"initial_box":"#2b7856","secondary_box":"#26739d","correction_box":"#a96819","wave":"#8b427c"}
MA_COLORS = ("#bd7028","#26739d","#2b7856","#8b427c","#607d8b","#495a4e")


def structure_figure(symbol, evidence, annotations, *, zone, observed_at=None):
    through = evidence.bars if observed_at is None else evidence.bars.loc[:observed_at]
    bars = through.tail(200).copy()
    bars.index = bars.index.tz_convert(zone).tz_localize(None)
    figure = go.Figure(daily_candlestick(bars,symbol))
    for level,color in zip(LEVELS[evidence.interval],MA_COLORS):
        if level>1 and bars[f"MA{level}"].notna().any():
            figure.add_scatter(x=bars.index,y=bars[f"MA{level}"],name=f"MA{level}",mode="lines",
                               line={"color":color,"width":1.3},connectgaps=False)
    for event in annotations:
        if (event.input_sha256!=evidence.source_sha256
                or (observed_at is not None and pd.Timestamp(event.recorded_at)>observed_at)):
            continue
        start, end = (pd.Timestamp(value).tz_convert(zone).tz_localize(None)
                      for value in (event.anchor_start,event.anchor_end))
        if start not in bars.index or end not in bars.index:
            continue
        lower, upper = float(event.start_price), float(event.end_price)
        line = {"color":COLORS[event.kind],"width":2}
        figure.add_shape(type="line" if event.kind=="wave" else "rect",x0=start,x1=end,y0=lower,y1=upper,
                         line=line,editable=False,label={"text":f"{KINDS[event.kind]} MA{event.ma_level}"})
    figure.update_xaxes(type="date",rangeslider_visible=False,hoverformat="%Y-%m-%d %H:%M")
    figure.update_yaxes(side="right")
    figure.update_layout(height=430,template="plotly_white",margin=dict(l=10,r=12,t=30,b=30),dragmode="pan",
                         legend=dict(orientation="h",y=1.14))
    return figure


def _render_structure_form(symbol,evidence,zone,records,key):
    completed = tuple(evidence.bars.tail(200)["Close"].dropna().index)
    if len(completed)<2:
        st.info("至少需要兩根完整 K 線才可加入標註。")
        return

    def display(timestamp):
        return timestamp.tz_convert(zone).strftime("%Y-%m-%d %H:%M")

    with st.form(f"{key}_annotation"):
        kind = st.selectbox("標註類型",tuple(KINDS),format_func=KINDS.get,key=f"{key}_kind")
        ma_level = st.selectbox("均線級數",LEVELS[evidence.interval],format_func=lambda n:f"MA{n}",key=f"{key}_ma")
        left,right = st.columns(2)
        start = left.selectbox("起點收盤",completed,format_func=display,key=f"{key}_start")
        end = right.selectbox("終點收盤",completed,index=len(completed)-1,format_func=display,key=f"{key}_end")
        first = left.number_input("箱底／波段起點價格",min_value=0.0,value=None,key=f"{key}_first")
        last = right.number_input("箱頂／波段終點價格",min_value=0.0,value=None,key=f"{key}_last")
        submitted = st.form_submit_button("加入人工結構標註")
    if submitted:
        try:
            event = record_manual_structure(symbol,evidence,kind=kind,ma_level=ma_level,start=start,end=end,
                                            start_price=first,end_price=last)
        except ValueError as error:
            st.warning(str(error))
        else:
            records.append(event)


def render_structure_reference(account,symbol):
    scope = AccountScope.from_session(account)
    state = st.session_state.get(STATE_KEY)
    if state is None or state["owner"]!=scope:
        state = {"owner":scope,"series":None,"records":[]}
        st.session_state[STATE_KEY] = state
    key = f"workbench_structure_{sha256(symbol.encode()).hexdigest()[:12]}"
    with st.expander("多級數 K 線與人工結構標註"):
        interval = st.selectbox("研究 K 線週期",tuple(INTERVAL_NAMES),index=2,
                                format_func=INTERVAL_NAMES.get,key=f"{key}_period")
        if st.button("讀取完整 K 線",key=f"{key}_read"):
            try:
                series,zone,source = read_structure_bars(symbol,interval)
            except ValueError as error:
                state["failed"] = (symbol,interval)
                st.warning(str(error))
            except (TypeError,RuntimeError,OSError) as error:
                state["failed"] = (symbol,interval)
                st.warning(failure_message(error,"暫時無法核對 K 線。"))
            else:
                state["series"] = (symbol,interval,series,zone,source)
                state["failed"] = None
        if st.toggle("匯入結構快照",key=f"{key}_import_open"):
            document = st.file_uploader("結構快照 JSON",type=["json"],key=f"{key}_import_file")
            if st.button("核對並讀取快照",disabled=document is None,key=f"{key}_import"):
                try:
                    series,zone,source,events = decode_structure_snapshot(document.getvalue(),symbol,interval)
                except ValueError as error:
                    st.warning(str(error))
                else:
                    state["series"] = (symbol,interval,series,zone,source)
                    state["failed"] = None
                    state["records"] = list(dict.fromkeys((*state["records"],*events)))
                    st.success("已重建備份 K 線與已保存的人工標註。")
        saved = state["series"]
        if saved is None or saved[:2]!=(symbol,interval):
            return
        evidence,zone,source = saved[2:]
        st.text(source)
        st.caption(f"時區 {zone} · 資料查核 {evidence.observed_at.tz_convert(zone):%Y-%m-%d %H:%M}。"
                   "採原始價格，圖中箱體及波段由使用者標註。")
        if state.get("failed")== (symbol,interval):
            st.caption("資料未更新，沿用上次已查核的 K 線。")
        if evidence.missing:
            st.warning(f"有 {len(evidence.missing)} 根完整週期的來源資料待補，均線依完整資料顯示。")
        chart_key = f"{key}_{interval}_{evidence.source_sha256[:12]}"
        replay = st.toggle("按保存時點回看",key=f"{chart_key}_replay")
        observed_at = pd.Timestamp.now(tz="UTC")
        if replay:
            events = available_structure_events(state["records"],symbol=symbol,interval=interval,observed_at=observed_at)
            checkpoints = sorted(set(evidence.bars.index)
                                 | {evidence.observed_at}
                                 | {pd.Timestamp(event.recorded_at) for event in events
                                    if event.input_sha256==evidence.source_sha256})
            observed_at = st.select_slider("回看截至",checkpoints,value=checkpoints[-1],
                format_func=lambda stamp:stamp.tz_convert(zone).strftime("%Y-%m-%d %H:%M:%S"),
                key=f"{chart_key}_as_of")
            st.caption("依保存的行情逐根顯示。人工標註會在原紀錄時間出現。")
        else:
            _render_structure_form(symbol,evidence,zone,state["records"],chart_key)
            observed_at = pd.Timestamp.now(tz="UTC")
        events = available_structure_events(state["records"],symbol=symbol,interval=interval,observed_at=observed_at)
        drawing_scope = f"replay:{observed_at.isoformat()}" if replay else "current"
        render_chart_workspace(structure_figure(symbol,evidence,events,zone=zone,observed_at=observed_at),scope,
            f"structure:{symbol}:{interval}:{evidence.source_sha256}:{drawing_scope}",
            f"{symbol} 結構研究 K 線")
        if replay:
            return
        try:
            export = encode_structure_snapshot(symbol,zone,source,evidence,events)
        except ValueError as error:
            st.warning(str(error))
        else:
            st.download_button("下載 K 線與標註快照 JSON",export,file_name=f"structure-{symbol}-{interval}.json",
                               mime="application/json",key=f"{key}_download")
