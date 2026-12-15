"""Streamlit regression: controls and displayed results must describe the same run."""

from dataclasses import replace
import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest
from test_hedge_grid_event_alignment import DAYS, START, END, study, vendor_frame


def run_app():
    import streamlit as st
    from zhengxu.hedge_grid_view import render_hedge_grid
    account = st.radio("Account", [1, 2])
    page = st.radio("Page", ["hedge", "workbench"])
    if page == "hedge":
        render_hedge_grid({"id": account}, "3293.TWO")


class DraftStateTest(unittest.TestCase):
    def test_edit_navigation_failure_and_account_isolation(self):
        from zhengxu.hedge_grid_history import HedgeGridHistoryUnavailable

        history = replace(study(vendor_frame()), market=pd.Series(100., index=DAYS))
        with patch("zhengxu.hedge_grid_view.read_hedge_grid_history", side_effect=[
                history, HedgeGridHistoryUnavailable("fixture failure"),
        ]) as fetch, patch("zhengxu.hedge_grid_view.render_hedge_grid_ai") as ai:
            app = AppTest.from_function(run_app).run()
            def input_for(nodes, label):
                return next(item for item in nodes if item.label == label)
            def go():
                return input_for(app.button, "執行樣本外比較").click().run()
            def reserve(value):
                return input_for(app.number_input, "預留避險資金").set_value(value).run()

            app.text_input[0].set_value("2603.TW").run()
            app.date_input[0].set_value(START).run()
            app.date_input[1].set_value(END).run()
            fetch.assert_not_called()
            go()
            self.assertFalse(app.exception)
            ai.assert_called_once()
            self.assertTrue(app.dataframe)
            self.assertTrue(any("2603.TW" in item.value and "20,000.00" in item.value for item in app.caption))
            reserve(30000.0)
            self.assertFalse(app.dataframe)
            self.assertFalse(app.get("download_button"))
            self.assertFalse(any("研究工作流" in item.label for item in app.button))
            self.assertTrue(any("設定已變更" in item.value for item in app.info))
            app.radio[1].set_value("workbench").run()
            app.radio[1].set_value("hedge").run()
            self.assertEqual(app.text_input[0].value, "2603.TW")
            self.assertEqual(input_for(app.number_input,"預留避險資金").value, 30000.0)
            self.assertFalse(app.dataframe)
            self.assertEqual(fetch.call_count, 1)
            ai.assert_called_once()
            go()
            self.assertFalse(app.dataframe)
            self.assertTrue(any("fixture failure" in item.value for item in app.warning))
            reserve(20000.0)
            self.assertFalse(app.dataframe)
            app.radio[0].set_value(2).run()
            self.assertEqual(app.text_input[0].value, "3293.TWO")
            self.assertFalse(app.dataframe)
            self.assertFalse(app.exception)
            self.assertEqual(fetch.call_count, 2)
