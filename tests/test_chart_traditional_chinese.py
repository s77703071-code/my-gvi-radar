from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu import chart_tools, chart_view
from zhengxu.chart_language import LEGACY_TOOLS_ZH

SCRIPT = """
import pandas as pd
from zhengxu.chart_view import render_chart
index = pd.date_range("2026-12-16 09:00", periods=80, freq="5min")
prices = pd.DataFrame({"Open": 280, "High": 284, "Low": 277, "Close": 281,
                       "Volume": 50000}, index=index)
render_chart({"id":17}, "測試公司", 0.0, index.strftime("%m-%d %H:%M").tolist(), prices,
             [{"period":5,"color":"#000000"}],
             ["KD","MACD","RSI","BIAS（乖離率）","ATR（波動幅度）","OBV（能量潮）","CCI（順勢指標）","ADX（趨勢強度）"],
             ["EMA 12","成交量均線（20）"], "2603.TW", "5分鐘", 1.0)
"""


def test_real_chart_renderer_uses_chinese_ohlc_legends_and_indicator_axes():
    with patch.object(chart_view,"render_chart_workspace") as workspace:
        app=AppTest.from_string(SCRIPT).run()
        assert not app.exception
        fig=workspace.call_args.args[0]
        assert fig.data[0].hoverinfo=="text"
        text=fig.data[0].text[0]
        for part in ("2026年12月16日 09:00","開盤價：280.00","最高價：284.00",
                     "最低價：277.00","收盤價：281.00","成交量：50,000"):
            assert part in text
        labels={trace.name for trace in fig.data}
        assert {"12 期指數移動平均線","5 期均線","均線差","快線","慢線"} <= labels
        assert fig.layout.yaxis3.title.text == "隨機指標"
        assert fig.layout.yaxis5.title.text == "相對強弱指標（14）"
        assert all(not any(x in title for x in ("EMA","MACD","RSI","DIF","ATR","CCI","OBV")) for title in labels)
        assert all("日期：" in trace.hovertemplate[0] for trace in fig.data if trace.type!="candlestick")
        assert "5 期均線：" in " ".join(w.value for w in app.markdown)


def test_default_and_legacy_toolbars_avoid_english_tool_names_without_losing_erase():
    root=Path(chart_view.__file__).parent
    workspace=(root/"chart_workspace.html").read_text(encoding="utf-8")
    assert "displayModeBar: false" in workspace and "下載圖表" in workspace and "Plotly.downloadImage" in workspace
    assert LEGACY_TOOLS_ZH["Erase active shape"] == "擦除標記"
    class Sink:
        def iframe(self, text, **kwargs):
            self.text=text
    sink=Sink()
    chart_tools.render_plotly_delete_hotkey(sink,"test")
    assert "擦除標記" in sink.text and "translateToolbar(graph)" in sink.text
    assert "button.dataset.zhengxuErase === '1'" in sink.text
