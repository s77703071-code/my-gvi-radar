from dataclasses import replace
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu import chart_view
from zhengxu.chart_quotes import displayed_chart_quote, download_chart_history, official_daily_chart_gap
from zhengxu.quote_contract import MarketQuote, QuoteKind, QuoteStatus


def test_displayed_price_and_gap_do_not_use_official_data_to_construct_a_bar():
    chart = MarketQuote("2207.TW", "Yahoo Finance", QuoteKind.CHART_BAR, QuoteStatus.AVAILABLE,
                        Decimal("540"), date(2026, 12, 15))
    official = MarketQuote("2207.TW", "TWSE", QuoteKind.OFFICIAL_CLOSE, QuoteStatus.AVAILABLE,
                           Decimal("541"), date(2026, 12, 15))
    visible = pd.DataFrame({"Close": [537]}, index=pd.DatetimeIndex(["2026-12-14"]))
    research = displayed_chart_quote(chart, visible, "1d")
    assert research.price == Decimal("537")
    assert research.as_of == date(2026, 12, 14)
    gap = official_daily_chart_gap(official, research, "1d")
    assert "2026-12-14" in gap and "2026-12-15" in gap and "未以單一收盤價補造" in gap
    assert official_daily_chart_gap(official, research, "1wk") is None
    assert official_daily_chart_gap(official, chart, "1d") is None
    assert official_daily_chart_gap(replace(official, symbol="3293.TWO"), research, "1d") is None


def test_chart_and_radar_download_can_share_ohlc_validation():
    source = pd.DataFrame({"Open":[535, 541], "High":[543, float("nan")],
                           "Low":[533, 531], "Close":[537, 540], "Volume":[100, 120]},
                          index=pd.DatetimeIndex(["2026-12-14", "2026-12-15"]))
    cfg = {"p": "2y", "i": "1d"}
    with patch("zhengxu.chart_quotes.yf.download", return_value=source) as download:
        chart = download_chart_history("2207.TW", cfg)
        radar = download_chart_history("2207.TW", cfg, timeout=8)
        assert chart.equals(radar)
        assert list(radar.index) == [pd.Timestamp("2026-12-14")]
        assert radar.Close.iloc[-1] == 537
        assert download.call_args.kwargs["timeout"] == 8


def test_2207_chart_axis_uses_visible_candles_instead_of_old_scale():
    app = """
import pandas as pd
from zhengxu.chart_view import render_chart
days = pd.bdate_range(end="2026-12-14", periods=125)
frame = pd.DataFrame({"Open":[2000]*5+[535]*120, "High":[2100]*5+[542]*120,
                      "Low":[1900]*5+[530]*120, "Close":[2050]*5+[537]*120,
                      "Volume":[1000]*125}, index=days)
frame.attrs["quote_caption"] = "Yahoo Finance · K 棒日期 2026-12-14"
frame.attrs["quote_gap"] = "沒有 2026-12-15 的日 K"
render_chart({"id":1}, "和泰車", 0.0, days.strftime("%Y-%m-%d").tolist(),
             frame, [], [], [], "2207.TW", "1日", 1.0)
"""
    figures = []
    with patch.object(chart_view, "render_chart_workspace",
                      side_effect=lambda figure, *args: figures.append(figure)):
        ui = AppTest.from_string(app).run()
        assert not ui.exception
        assert any("2026-12-14" in caption.value for caption in ui.caption)
        assert any("2026-12-15" in warning.value for warning in ui.warning)
        chart = figures[-1]
        low, high = chart.layout.yaxis.range
        assert low < 530 < 537 < 542 < high < 600
        assert chart.data[0].close[-1] == 537
        assert chart.layout.yaxis2.range is None
        ui.selectbox[0].select("全部資料").run()
        assert figures[-1].layout.yaxis.range[1] > 2100
