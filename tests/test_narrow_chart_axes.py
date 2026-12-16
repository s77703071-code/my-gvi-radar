from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from zhengxu import chart_view


def test_actual_candlestick_renderer_formats_trading_dates_and_reserves_label_space():
    with patch.object(chart_view, "render_chart_workspace") as workspace:
        app = AppTest.from_string("""
import pandas as pd
from zhengxu.chart_view import render_chart
index = pd.date_range("2026-01-01", periods=120, freq="B")
data = pd.DataFrame({"Open": 45, "High": 48, "Low": 40, "Close": 44,
                     "Volume": 10000000}, index=index)
render_chart({"id": 1}, "長榮", 0.0, index.strftime("%Y-%m-%d").tolist(),
             data, [], [], [], "2603.TW", "日K", 1.0)
""").run()
        assert not app.exception
        layout = workspace.call_args.args[0].layout
        assert layout.xaxis.showticklabels is False
        assert layout.xaxis2.showticklabels is True
        assert layout.xaxis2.tickformat == "%Y-%m-%d"
        assert layout.xaxis2.nticks == 4
        assert layout.yaxis.automargin and layout.yaxis2.automargin
