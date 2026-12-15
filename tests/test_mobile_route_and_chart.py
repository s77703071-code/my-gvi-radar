"""Offline regressions for chart transitions, Enter and the issuer-verified name."""

import unittest

import pandas as pd
from streamlit.testing.v1 import AppTest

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
