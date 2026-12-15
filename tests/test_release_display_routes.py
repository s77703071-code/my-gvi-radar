from unittest import TestCase
from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from zhengxu import application, market_data, research_workflow_view
from zhengxu.explanations import _render_market_psychology_guide
from zhengxu.module_registry import RADAR, RADAR_DISPLAY_NAME, module_display_name


class ReleaseDisplayRoutes(TestCase):
    def test_logged_out_home_login_demo_do_not_fetch_market_indexes(self):
        with (
            patch.object(application, "init_db"),
            patch.object(application, "feature_enabled", return_value=False),
            patch.object(market_data, "_fetch_market_index_history", side_effect=AssertionError("unauthorized index read")) as fetch,
            patch.object(research_workflow_view, "_read_daily_quote", side_effect=AssertionError("live demo quote")) as live,
        ):
            app = AppTest.from_string("from zhengxu.application import run\nrun()").run()
            self.assertFalse(app.exception)
            self.assertFalse(app.metric)
            app.button(key="open_public_demo").click().run()
            self.assertFalse(app.exception)
            symbol = next(element for element in app.text_input if element.label == "研究股票代碼")
            self.assertEqual(symbol.value, "AAPL")
            next(element for element in app.button if element.label == "執行研究").click().run()
            self.assertFalse(app.exception)
            run, = app.session_state[research_workflow_view.WORKFLOW_STATE]["runs"]
            self.assertEqual(run.symbol, "AAPL")
            self.assertTrue(run.demo)
            self.assertEqual(run.quote.source, "固定示範")
            app.button(key="close_public_demo").click().run()
            app.button(key="open_account_login").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.metric)
            fetch.assert_not_called()
            live.assert_not_called()

    def test_display_caption_not_route_identifier(self):
        self.assertEqual(module_display_name(RADAR), RADAR_DISPLAY_NAME)
        self.assertNotIn("華爾街", RADAR_DISPLAY_NAME)
        auth = {"id": 1}

        def render(_, stock, module, style):
            self.assertEqual(module, RADAR)
            st.subheader(module_display_name(module))
            _render_market_psychology_guide(st, module, style)

        with (
            patch.object(application, "init_db"),
            patch.object(application, "render_account_gate", return_value=auth),
            patch.object(application, "init_account_watchlist"),
            patch.object(application, "read_access", return_value={}),
            patch.object(application, "feature_enabled", return_value=False),
            patch.object(application, "_render_investment_workbench"),
            patch.object(application, "render_analysis", side_effect=render) as render_mock,
        ):
            app = AppTest.from_string("from zhengxu.application import run\nrun()").run()
            self.assertFalse(app.exception)
            nav = app.selectbox(key="sidebar_strategy_selector")
            self.assertTrue(any(RADAR_DISPLAY_NAME in item for item in nav.options))
            self.assertFalse(any("華爾街" in item for item in nav.options))
            next(button for button in app.button if button.label == RADAR_DISPLAY_NAME).click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["sidebar_strategy_selector"], RADAR)
            self.assertEqual([item.value for item in app.subheader], [RADAR_DISPLAY_NAME])
            self.assertTrue(any("價值條件" in item.value for item in app.info))
            render_mock.assert_called_once()
