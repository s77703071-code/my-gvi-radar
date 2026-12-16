from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import json

import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu import application, panel, radar_view
from zhengxu.module_registry import RADAR_DISPLAY_NAME
from zhengxu.taiwan_financials import SOURCES
from zhengxu.taiwan_radar_book import FEEDS, TW_CATEGORY_FEEDS, TaiwanRadarBooks


def csv_http(*rows):
    response = Mock(status_code=200)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=None)
    response.iter_content.return_value = [
        ("\ufeff出表日期,年度,季別,公司代號,每股參考淨值\r\n" + "\r\n".join(rows)).encode()
    ]
    return response


def json_http(*rows):
    response = csv_http()
    response.iter_content.return_value = [json.dumps(list(rows)).encode()]
    return response


def balance_row(code, value, date="1151215"):
    return {"公司代號": code, "出表日期": date, "年度": "115", "季別": "3", "每股參考淨值": value}


def read_clock():
    return datetime(2026, 12, 16, tzinfo=timezone.utc)


def test_official_book_does_not_reuse_wrong_market_or_future_report():
    fetch = Mock(side_effect=lambda url, **_: csv_http(
        "1151215,115,3,3293,53.20", "1151215,115,3,1815,-5", "1151215,115,3,6269,7",
        "1151215,115,3,6269,9"
    ) if url == FEEDS["TWO"][1] else json_http(balance_row("2603", "42.15")))
    batch = TaiwanRadarBooks(fetch, read_clock)
    assert batch.read("3293.TWO", date(2026, 12, 14))[0] is None
    assert "晚於價格日期" in batch.read("3293.TWO", date(2026, 12, 14))[1]
    assert batch.read("3293.TWO", date(2026, 12, 15))[0] == 53.2
    assert "沒有正值" in batch.read("1815.TWO", date(2026, 12, 15))[1]
    assert "重複" in batch.read("6269.TWO", date(2026, 12, 15))[1]
    assert "未列此代號" in batch.read("3293.TW", date(2026, 12, 15))[1]
    assert batch.read("2603.TW", date(2026, 12, 15))[0] == 42.15
    assert fetch.call_count == 2


def test_radar_entry_records_batched_book_provenance_and_drops_proxies(monkeypatch):
    symbols = ("2603.TW", "2207.TW", "3293.TWO", "1815.TWO")
    def official(url, **_):
        if url == SOURCES["twse_balance"].url:
            return json_http(balance_row("2603", "65.25"))
        if url == TW_CATEGORY_FEEDS["diversified"][1]:
            return json_http(balance_row("2207", "33.7"))
        assert url == FEEDS["TWO"][1]
        return csv_http("1151215,115,3,3293,55", "1151215,115,3,1815,23")
    fetch = Mock(side_effect=official)
    monkeypatch.setattr(application, "init_db", lambda: None)
    monkeypatch.setattr(application, "render_account_gate", lambda: {"id": 17})
    monkeypatch.setattr(application, "read_access", lambda *_: {})
    monkeypatch.setattr(application, "_render_investment_workbench", lambda *_: None)
    monkeypatch.setattr(panel, "_render_market_overview", lambda *_: None)
    monkeypatch.setattr(radar_view, "AUTO_TW_UNIVERSE", symbols)
    monkeypatch.setattr(radar_view, "TaiwanRadarBooks", lambda: TaiwanRadarBooks(fetch, read_clock))
    monkeypatch.setattr(radar_view, "DB_FILE", ":memory:")
    monkeypatch.setattr(radar_view, "signature_save_to_db", lambda *a, **k: {
        "book_value": 999.0, "bv_source": "TWSE/TPEx 同資料日收盤與 PB 估算值",
        "roe": .5, "roe_source": "TWSE/TPEx 同資料日 PB/PE代理值",
    })
    monkeypatch.setattr(radar_view, "calculate_chip_and_backtest", lambda *_: (None, "資料不足", None))
    monkeypatch.setattr(radar_view.yf, "Ticker", lambda t: SimpleNamespace(
        info={"returnOnEquity": .2} if t != "1815.TWO" else {}
    ))
    monkeypatch.setattr(radar_view.yf, "download", lambda *a, **k: pd.DataFrame(
        {"Close": [100.] * 60, "Volume": [50] * 60}, index=pd.bdate_range(end="2026-12-15", periods=60)
    ))

    view = AppTest.from_string("from zhengxu.application import run\nrun()").run()
    next(w for w in view.button if w.label == RADAR_DISPLAY_NAME and w.key.startswith("workbench_menu_")).click().run()
    next(w for w in view.button if "掃描台股核心名單" in w.label).click().run()
    assert not view.exception
    report = view.session_state["stock_screen_result"]["audit"]["records"]
    for symbol, expected in (("2603.TW", "TWSE"), ("2207.TW", "TWSE"), ("3293.TWO", "TPEx")):
        assert report[symbol]["status"] == "通過"
        detail = report[symbol]["details"][0]
        assert expected in detail["每股淨值來源"] and "2026-12-15" in detail["每股淨值來源"]
    assert report["2603.TW"]["details"][0]["資料"] == f"{.6525*(1.2**5):.4f}"
    assert report["1815.TWO"]["status"] == "資料不足"
    assert "缺有效 ROE" in report["1815.TWO"]["reason"]
    assert "缺正值每股淨值" not in report["1815.TWO"]["reason"]
    assert fetch.call_count == 3
    assert "異業資產負債表" in report["2207.TW"]["details"][0]["每股淨值來源"]


def test_failed_provider_is_reported_once_per_symbol_but_fetched_once_per_market():
    fetch = Mock(side_effect=TimeoutError("upstream details must never reach the view"))
    audit = Mock()
    books = TaiwanRadarBooks(fetch, read_clock)
    for symbol in ("2603.TW", "2317.TW"):
        assert books.read(symbol, date(2026, 12, 15), audit) == (
            None, "TWSE 一般業資產負債表：逾時"
        )
    assert fetch.call_count == 2
    assert audit.call_count == 2


def test_twse_schema_failure_uses_csv_once_without_backfilling_earlier_price():
    fetch = Mock(side_effect=lambda url, **_: json_http({"other_schema": 123})
                 if url == SOURCES["twse_balance"].url else csv_http("1151216,115,3,2603,42.15"))
    batch = TaiwanRadarBooks(fetch, read_clock)
    assert "晚於價格日期" in batch.read("2603.TW", date(2026, 12, 15))[1]
    value, source = batch.read("2603.TW", date(2026, 12, 16))
    assert value == 42.15 and "OpenAPI" not in source
    assert [call.args[0] for call in fetch.call_args_list] == [SOURCES["twse_balance"].url, FEEDS["TW"][1]]



def test_financial_holding_plate_is_batched_and_keeps_date_and_issuer_boundaries():
    def official(url, **_):
        assert url == TW_CATEGORY_FEEDS["financial_holding"][1]
        return json_http(balance_row("2881", "12.5", "1151216"),
                         balance_row("2882", "3", "1151216"),
                         balance_row("2891", "0", "1151216"))
    fetch = Mock(side_effect=official)
    batch = TaiwanRadarBooks(fetch, read_clock)
    assert "晚於價格日期" in batch.read("2881.TW", date(2026, 12, 15))[1]
    assert batch.read("2881.TW", date(2026, 12, 16))[0] == 12.5
    assert "金控業資產負債表" in batch.read("2882.TW", date(2026, 12, 16))[1]
    assert "沒有正值" in batch.read("2891.TW", date(2026, 12, 16))[1]
    assert fetch.call_count == 1


def test_category_failure_is_not_hidden_by_general_data():
    fetch = Mock(side_effect=TimeoutError())
    audit = Mock()
    batch = TaiwanRadarBooks(fetch, read_clock)
    value, reason = batch.read("2207.TW", date(2026, 12, 16), audit)
    assert value is None and "異業資產負債表" in reason and "逾時" in reason
    assert fetch.call_count == 1 and audit.call_count == 1
