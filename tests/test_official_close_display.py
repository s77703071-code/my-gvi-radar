from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

from zhengxu import official_close as official


def fail_board(_):
    raise requests.Timeout("fixture")


def test_expanded_twse_fallback_validates_symbol_day_and_volume():
    today = official.eligible_day(datetime.now(official.TAIPEI))
    for symbol in ("2603", "2207"):
        with patch.object(official, "latest_reports", side_effect=fail_board), patch.object(
            official, "_twse_rows", return_value=[(today, "100.50", "1,000")],
        ) as stock:
            close = official.fetch_taiwan_market_close(symbol + ".TW")
            assert (close.trading_day, close.price) == (today, Decimal("100.50"))
            stock.assert_called_once_with(symbol, today, columns=("收盤價", "成交股數"))
        for malformed in ([(today, "100", "0")], [(today, "1,,000", "1000")]):
            with patch.object(official, "latest_reports", side_effect=fail_board), patch.object(
                official, "_twse_rows", return_value=malformed,
            ):
                try:
                    official.fetch_taiwan_market_close(symbol + ".TW")
                except official.OfficialCloseMissing:
                    pass
                else:
                    raise AssertionError("Invalid quote must not be shown")


def test_panel_differentiates_date_and_pilot_limits():
    script = '''
from datetime import date
from decimal import Decimal
from zhengxu.official_close import render_official_close
from zhengxu.quote_contract import MarketQuote, QuoteKind, QuoteStatus
render_official_close("2603.TW", chart_quote=MarketQuote("2603.TW", "Yahoo Finance",
    QuoteKind.CHART_BAR, QuoteStatus.AVAILABLE, Decimal("96"), date(2026,12,15), "TWD"))
'''
    with patch.object(official, "feature_enabled", return_value=False), patch.object(
        official, "read_taiwan_close"
    ) as read:
        app = AppTest.from_string(script).run()
        assert any("正式收盤價未開放" in item.value for item in app.info)
        read.assert_not_called()
    close = official.OfficialClose(datetime(2026, 12, 16).date(), Decimal("103"), datetime.now(official.TAIPEI))
    with patch.object(official, "feature_enabled", side_effect=lambda flag: flag == "GVI_TAIWAN_MARKET_CLOSES"), patch.object(
        official, "read_taiwan_close", return_value=(close,None,None),
    ):
        app = AppTest.from_string(script).run()
        assert not app.exception
        assert any("2026-12-16" in caption.value and "TWSE" in caption.value for caption in app.caption)
        assert any("2026-12-15" in caption.value and "Yahoo" in caption.value for caption in app.caption)
        assert any("日期不同" in alert.value for alert in app.warning)
