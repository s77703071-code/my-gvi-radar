"""Offline regressions for chart transitions, Enter and the issuer-verified name."""

import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu import chart_quotes, workbench
from zhengxu.hedge_grid_equity_chart import equity_chart_figure


_UI = """
import streamlit as st
from zhengxu.application import _render_platform_view
from zhengxu.foundation import AccountScope
from zhengxu.market_data import STOCK_NAME_MAP
from zhengxu.workbench import _render_sidebar_stock_search
scope = AccountScope(1, None)
ticker = _render_sidebar_stock_search()
def chart(ticker):
    st.subheader(f"{STOCK_NAME_MAP.get(ticker, ticker)}（{ticker}）")
def other():
    st.subheader("投資工作台")
if st.sidebar.button("投資工作台", key="go_home"):
    st.session_state.pop("sidebar_strategy_selector", None)
module = st.session_state.get("sidebar_strategy_selector")
if module:
    _render_platform_view(scope, module, chart, ticker)
else:
    _render_platform_view(scope, "投資工作台", other)
"""


class MobileRouteAndChartTests(unittest.TestCase):
    def test_submit_routes_to_klines_and_replaces_symbol_and_module(self):
        app = AppTest.from_string(_UI).run()
        self.assertEqual([header.value for header in app.subheader], ["投資工作台"])
        submit = lambda: next(button for button in app.button if button.label == "開啟個股 K 線").click().run()
        submit()
        # Verified against TPEx and the issuer (IGS), not a romanized name guess.
        self.assertEqual([header.value for header in app.subheader], ["鈊象（3293.TWO）"])
        app.text_input(key="stock_search_query").set_value(" 2603.tw ")
        submit()
        self.assertEqual([header.value for header in app.subheader], ["長榮（2603.TW）"])
        self.assertEqual(app.session_state["selected_stock_input"], "2603.TW")
        app.text_input(key="stock_search_query").set_value("invalid! ticker")
        submit()
        self.assertIn("目前標的未更改", app.warning[0].value)
        self.assertEqual([header.value for header in app.subheader], ["長榮（2603.TW）"])
        app.button(key="go_home").click().run()
        self.assertEqual([header.value for header in app.subheader], ["投資工作台"])
        self.assertFalse(app.exception)

    def test_tpex_company_search_uses_verified_name_and_market(self):
        app = AppTest.from_string(_UI).run()
        def submit(query):
            app.text_input(key="stock_search_query").set_value(query)
            next(x for x in app.button if x.label == "開啟個股 K 線").click().run()
            self.assertFalse(app.exception)

        submit(" 長榮 ")
        self.assertEqual([x.value for x in app.subheader], ["長榮（2603.TW）"])
        submit("1815.TW")
        self.assertTrue(any("富喬" in x.value and "1815.TWO" in x.value for x in app.warning))
        self.assertEqual(app.session_state["selected_stock_input"], "2603.TW")
        for alias in ("富喬", "１８１５", "1815.two"):
            submit(alias)
            self.assertEqual([x.value for x in app.subheader], ["富喬（1815.TWO）"])
            self.assertFalse(app.warning)
        with patch.dict(workbench.STOCK_NAME_MAP, {"9999.TW": "富喬"}):
            resolved, warning = workbench._stock_search_lookup("富喬")
            self.assertIsNone(resolved)
            self.assertIn("符合多個標的", warning)

    def test_bare_listed_and_otc_symbols_dispatch_through_canonical_quote_cache(self):
        script = _UI.replace(
            'st.subheader(f"{STOCK_NAME_MAP.get(ticker, ticker)}（{ticker}）")',
            'st.subheader(f"{STOCK_NAME_MAP.get(ticker, ticker)}（{ticker}）")\n'
            '    from zhengxu.chart_quotes import load_chart_market_quote\n'
            '    _, quote = load_chart_market_quote(ticker, {"p": "1mo", "i": "1d"})\n'
            '    st.text(quote.status.value)',
        )
        values = {"2603.TW": 100, "3293.TWO": 500, "NVDA": 150, "0700.HK": 400}
        def get_chart(symbol, _config):
            value = values.get(symbol)
            return None if value is None else pd.DataFrame({"Close": [value]}, index=pd.date_range("2026-12-15", periods=1))
        with patch.object(chart_quotes, "_current_chart_frame", side_effect=get_chart) as fetch:
            app = AppTest.from_string(script).run()
            def submit(value):
                app.text_input(key="stock_search_query").set_value(value)
                next(button for button in app.button if button.label == "開啟個股 K 線").click().run()
                self.assertFalse(app.exception)

            for query, resolved, title in ((" 2603 ", "2603.TW", "長榮（2603.TW）"),
                                           ("3293", "3293.TWO", "鈊象（3293.TWO）"),
                                           ("nvda", "NVDA", "輝達（NVDA）"),
                                           ("0700.hk", "0700.HK", "0700.HK（0700.HK）")):
                submit(query)
                self.assertEqual(app.session_state["selected_stock_input"], resolved)
                self.assertEqual(app.session_state["stock_search_query"], resolved)
                self.assertEqual([header.value for header in app.subheader], [title])
                self.assertEqual(fetch.call_args.args[0], resolved)
                self.assertEqual(app.text[0].value, "available")

            submit("9999")
            self.assertIn("無法從官方或內建清單唯一確認 9999 的市場", app.warning[0].value)
            self.assertEqual(app.session_state["selected_stock_input"], "0700.HK")
            submit("9999.TWO")
            self.assertEqual(fetch.call_args.args[0], "9999.TWO")
            self.assertEqual(app.text[0].value, "unavailable")
            self.assertEqual({key[0] for key in app.session_state["public_chart_quote_cache"]}, set(values))
            values.pop("2603.TW")
            submit("2603")
            self.assertEqual(app.text[0].value, "last_valid")

    def test_ambiguous_catalog_matches_do_not_guess(self):
        with patch.dict(workbench.STOCK_NAME_MAP, {"9999.TW": "樣本一", "9999.TWO": "樣本二"}):
            symbol, error = workbench._stock_search_lookup("9999")
            self.assertIsNone(symbol)
            self.assertIn("無法從官方或內建清單唯一確認", error)
            self.assertEqual(workbench._stock_search_lookup("9999.TWO"), ("9999.TWO", None))

    def test_equity_range_and_chart_identity_follow_only_current_run(self):
        dates = pd.date_range("2026-06-03", periods=3)
        first = pd.DataFrame({"傳統網格": [120_000, 170_000, 230_000]}, index=dates)
        second = pd.DataFrame({"傳統網格": [100_000, 99_000, 102_000]}, index=dates)
        old, old_key = equity_chart_figure(first, "TWD", run_revision=1)
        new, new_key = equity_chart_figure(second, "TWD", run_revision=2)
        self.assertNotEqual(old_key, new_key)
        self.assertNotEqual(old.layout.uirevision, new.layout.uirevision)
        self.assertEqual(equity_chart_figure(second, "TWD", run_revision=2)[1], new_key)
        self.assertNotEqual(equity_chart_figure(second, "TWD", run_revision=3)[1], new_key)
        lower, upper = new.layout.yaxis.range
        self.assertLess(lower, 99_000)
        self.assertGreater(upper, 102_000)
        self.assertLess(upper, 120_000)


if __name__ == "__main__":
    unittest.main()
