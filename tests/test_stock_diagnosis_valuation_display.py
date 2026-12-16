from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu import stock_diagnosis as diagnosis
from zhengxu.taiwan_valuation_history import TWSE, TWSE_CURRENT, parse_historical_valuations
from zhengxu.quote_contract import MarketQuote, QuoteKind, QuoteStatus


def test_independent_valuation_inputs():
    actual = diagnosis._valuation_details(100, {}, None, .20, None, "2026-Q3")
    assert actual[:4] == (None, .20, None, None)
    assert actual[5] == "2026-Q3"
    assert diagnosis._valuation_details(100, {}, 25, None, "2026-Q3", None)[2:4] == (4, None)


def official_valuation(day, symbol, row):
    return parse_historical_valuations(
        {"stat":"OK", "date":day.strftime("%Y%m%d"), "total":1, "fields":list(TWSE_CURRENT), "data":[row]},
        day, (symbol,), source_url=TWSE, observed_at=datetime(2026,12,16,22,tzinfo=timezone.utc)
    )[symbol]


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
    from types import SimpleNamespace
    report = SimpleNamespace(symbol=quote.symbol, trading_date=quote.as_of, pb=Decimal("4.16"),
                             pe=Decimal("20"), filing_quarter="115/3")
    with patch.object(diagnosis, "_official_diagnosis_valuation", return_value=(report, None, "替身無每股淨值")), patch.object(diagnosis, "DB_FILE", ":memory:"), patch.object(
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



def test_dec16_mega_financial_distinguishes_columns_and_ignores_both_proxy_generations():
    day, symbol = date(2026,12,16), "2886.TW"
    report = official_valuation(day, symbol, ["2886","兆豐金","46.95","3.73","114","17.58","1.71","115/3"])
    assert report.pe == Decimal("17.58") and report.pb == Decimal("1.71")
    frame = pd.DataFrame({"Open":46.20, "High":47.90, "Low":45.80, "Close":46.95, "Volume":1200},
                         index=pd.date_range("2026-11-01",end=day))
    quote = MarketQuote(symbol, "fixture", QuoteKind.CHART_BAR, QuoteStatus.AVAILABLE,
                        Decimal("46.95"), day, "TWD")
    contaminated = (46.95/17.58, .1542, .99, 46.95,
                    "TWSE/TPEx PB估算值", "TWSE/TPEx 同資料日 PB/PE代理值", 1797400000, None)
    script = """
from zhengxu.stock_diagnosis import render_stock_diagnosis
render_stock_diagnosis("", {"id":1}, {"p":"3mo","i":"1d"}, "一般白話", None, "", "", "2886.TW", "1日",
                       show_tactical_panel=False, show_official_close=False, show_stock_research=False)
"""
    with patch.object(diagnosis, "_official_diagnosis_valuation", return_value=(report, 27.53, "TWSE 金控業 2026 Q3")), patch.object(
        diagnosis, "load_chart_market_quote", return_value=(frame, quote)
    ), patch.object(diagnosis.yf, "Ticker", return_value=type("Provider", (), {"info":{}})()), patch.object(
        diagnosis, "signature_save_to_db"
    ), patch.object(diagnosis.sqlite3, "connect") as db:
        db.return_value.cursor.return_value.fetchone.return_value = contaminated
        app = AppTest.from_string(script).run()
        assert not app.exception and not app.error
        output = " ".join(str(m.value) for m in app.markdown)
        assert "PB：1.71 倍" in output and "PE（本益比）：17.58 倍" in output
        assert "每股淨值：27.53 元" in output
        assert "GVI：資料不足（缺 ROE）" in output and "ROE：資料不足" in output
        assert "15.42%" not in output and "PB：17.58" not in output


def test_missing_or_wrong_day_official_ratio_is_not_replaced_by_price_divided_by_book():
    day = date(2026,12,16)
    report = official_valuation(day, "2886.TW", ["2886","兆豐金","46.95","3.73","114","17.58","1.71","115/3"])
    for wrong_date in (date(2026,12,15),date(2026,12,17)):
        with patch.object(diagnosis, "_official_diagnosis_valuation", return_value=(report, None, "未取得")):
            book,roe,pb,gvi,_,_,why,pe = diagnosis._diagnosis_valuation_inputs(
                "2886.TW", 46.95, wrong_date, {}, (2.67, .15,
                "TWSE/TPEx 同資料日收盤與 PB 估算值","TWSE/TPEx PB/PE代理值"))
            assert (book,roe,pb,gvi,pe) == (None,)*5 and "官方股價淨值比未核對" in why
