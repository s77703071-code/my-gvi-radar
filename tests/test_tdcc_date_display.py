from streamlit.testing.v1 import AppTest


def test_tdcc_display_normalizes_dates_without_rewriting_source():
    app = AppTest.from_string("""
from unittest.mock import patch
from zhengxu.market_data import _render_tdcc_concentration
r = {"status":"ok", "date":"1151215", "previous_date":"20261211",
     "retail_pct":8., "retail_change_pp":1., "retail_shares":100,
     "big_pct":30., "big_change_pp":-1., "big_shares":500}
with patch("zhengxu.market_data.fetch_tdcc_concentration", return_value=r):
    _render_tdcc_concentration("2330.TW")
assert r["date"] == "1151215" and r["previous_date"] == "20261211"
""").run()
    assert not app.exception
    assert any("比較日期：2026-12-11 → 2026-12-15" in c.value for c in app.caption)
