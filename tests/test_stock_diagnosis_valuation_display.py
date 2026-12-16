from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu import stock_diagnosis as diagnosis
from zhengxu.quote_contract import MarketQuote, QuoteKind, QuoteStatus


def test_independent_valuation_inputs():
    actual = diagnosis._valuation_details(100, {}, None, .20, None, "2026-Q3")
    assert actual[:4] == (None, .20, None, None)
    assert actual[5] == "2026-Q3"
    assert diagnosis._valuation_details(100, {}, 25, None, "2026-Q3", None)[2:4] == (4, None)


def test_public_provider_inputs_render_through_diagnosis_route():
    frame = pd.DataFrame({"Open": 98.5, "High": 100., "Low": 97., "Close": 98.5, "Volume": 1000},
                         index=pd.date_range("2026-10-17", periods=60))
    quote = MarketQuote("1815.TWO", "fixture", QuoteKind.CHART_BAR, QuoteStatus.AVAILABLE,
                        Decimal("98.50"), date(2026, 12, 15), "TWD")

    class Provider:
        info = {"shortName": "富喬", "bookValue": 23.667, "returnOnEquity": .22343999,
                "freeCashflow": -1607833216, "marketCap": 59560665088,
                "financialCurrency": "TWD", "pegRatio": .55}
        def get_dividends(self, **kwargs):
            return pd.Series([.50], index=pd.DatetimeIndex(["2026-09-09"]))

    script = '''
from zhengxu.stock_diagnosis import render_stock_diagnosis
render_stock_diagnosis("", {"id":1}, {"p":"3mo","i":"1d"}, "一般白話", None, "", "", "1815.TWO", "1日",
                       show_tactical_panel=False, show_official_close=False, show_stock_research=False)
'''
    with patch.object(diagnosis, "DB_FILE", ":memory:"), patch.object(
        diagnosis, "load_chart_market_quote", return_value=(frame, quote)
    ), patch.object(diagnosis.yf, "Ticker", return_value=Provider()), patch.object(
        diagnosis, "signature_save_to_db"
    ), patch.object(diagnosis.sqlite3, "connect") as db:
        db.return_value.cursor.return_value.fetchone.return_value = (None, None, None, 98.5, None, None, 1797400000, None)
        app = AppTest.from_string(script).run()
        assert not app.exception
        assert not app.error
        output = " ".join(str(m.value) for m in app.markdown)
        for value in ("ROE：22.34%", "PB：4.16 倍", "GVI：0.6586", "-1,607,833,216.00（TWD）",
                      "PEG）：0.55", "殖利率：0.51%"):
            assert value in output
