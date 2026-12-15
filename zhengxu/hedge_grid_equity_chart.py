"""Net-value figure that resets view state for each completed hedge comparison."""

from hashlib import sha256
from math import isfinite

import plotly.graph_objects as go
import streamlit as st


def equity_chart_figure(chart, currency, *, run_revision=0):
    """Build solely from current data; never inherit prior plot ranges or hover."""
    values = []
    for value in chart.to_numpy().flat:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if isfinite(number):
            values.append(number)
    if not values:
        return None, None
    frame_json = chart.to_json(orient="split", date_format="iso", double_precision=15)
    fingerprint = sha256(f"{run_revision}\0{currency}\0{frame_json}".encode()).hexdigest()[:24]
    low, high = min(values), max(values)
    margin = max((high - low) * 0.07, max(abs(low), abs(high), 1) * 0.005)
    figure = go.Figure([
        go.Scatter(
            x=chart.index, y=chart[strategy], name=strategy, mode="lines", connectgaps=False,
            hovertemplate="%{x|%Y-%m-%d} · " + currency + " %{y:,.2f}<extra>%{fullData.name}</extra>",
        )
        for strategy in chart
    ])
    figure.update_layout(
        height=370, template="plotly_white", margin=dict(l=12, r=15, t=12, b=12),
        hovermode="closest", uirevision=fingerprint, hoverlabel=dict(namelength=-1),
        yaxis=dict(title=f"淨值（{currency}）", rangemode="normal",
                   range=[low - margin, high + margin], automargin=True),
        xaxis=dict(type="date", title="交易日", automargin=True),
        legend=dict(orientation="h", yanchor="top", y=-0.23),
    )
    return figure, f"hedge_grid_equity_{fingerprint}"


def render_hedge_grid_equity_chart(chart, currency, *, run_revision=0):
    figure, key = equity_chart_figure(chart, currency, run_revision=run_revision)
    if figure is None:
        st.info("目前試算沒有可繪製的淨值資料。")
        return
    st.plotly_chart(figure, key=key, width="stretch",
                    config={"responsive": True, "displayModeBar": False, "scrollZoom": False})
