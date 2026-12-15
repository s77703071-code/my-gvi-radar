"""Market filtering and mobile-accessible accounting display regressions."""

from dataclasses import replace
from decimal import Decimal
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

from test_hedge_grid_event_alignment import DAYS, END, HEDGE, POLICY, START, render_app, study, vendor_frame
from test_hedge_grid_independent_funding import comparison
from zhengxu.grid_accounting import GridAccounting


class HedgeResultScopeTest(unittest.TestCase):
    def test_close_cash_and_units_exclude_accrued_dividends(self):
        book = GridAccounting(1000)
        book.fill(3,100,Decimal("0.01"))
        book.accrue_distribution(5)
        mark = book.mark(110)
        self.assertEqual(mark.shares,Decimal(3))
        self.assertEqual(mark.cash,Decimal(697))
        self.assertEqual(mark.distribution_income,Decimal(15))
        self.assertEqual(mark.equity,Decimal(1042))
        _,_,result = comparison(replace(HEDGE,primary_budget=70000,reserve=20000))
        for path in result.paths:
            # Independent tally from actually booked orders, not the UI path.
            cash = Decimal(100000) - sum(fill.quantity*fill.price + fill.cost for fill in path.fills)
            self.assertLess(abs(cash-path.ending_cash),Decimal("0.000000000001"))
            shares = sum((fill.quantity for fill in path.fills if fill.sleeve=="main"), Decimal(0))
            hedge_shares = sum((fill.quantity for fill in path.fills if fill.sleeve=="hedge"), Decimal(0))
            self.assertLess(abs(shares-path.ending_main_shares),Decimal("0.000000000001"))
            self.assertLess(abs(hedge_shares-path.ending_hedge_shares),Decimal("0.000000000001"))

    def test_range_filter_blocks_artifacts_for_high_volatility_but_shows_accounting(self):
        history = replace(study(vendor_frame()),
                          market=pd.Series(np.resize([100.,104.,99.,102.,98.],len(DAYS)),index=DAYS))
        policy = replace(POLICY,extreme_annual_volatility_pct=200,extreme_daily_move_pct=15)
        with patch("zhengxu.hedge_grid_view._hedge_form",return_value=(
            True,"2603.TW","00632R.TW",START,END,HEDGE,policy,(7,(0.1425,0.3,0.05)),None,False,None,False
        )), patch("zhengxu.hedge_grid_view.read_hedge_grid_history",return_value=history), patch(
            "zhengxu.hedge_grid_view.capture_hedge_grid"
        ) as capture, patch("zhengxu.hedge_grid_view.render_hedge_grid_ai") as ai:
            app = AppTest.from_function(render_app).run()
        capture.assert_not_called()
        ai.assert_not_called()
        self.assertFalse(app.exception)
        self.assertTrue(any("僅供歷史觀察" in item.value and "高波動行情" in item.value for item in app.warning))
        self.assertTrue(any("不是只用所選狀態日" in item.value for item in app.caption))
        self.assertFalse(app.success)
        self.assertFalse(app.get("download_button"))
        self.assertFalse(any("研究工作流" in button.label for button in app.button))
        table = app.dataframe[0].value
        for column in ("期末現金","期末主標的股數","期末避險標的股數","模擬成交次數"):
            self.assertIn(column,table)
        self.assertTrue((table["模擬成交次數"]>0).all())

    def test_allowed_market_keeps_regular_evidence_controls(self):
        history = replace(study(vendor_frame()),market=pd.Series(100.,index=DAYS))
        with patch("zhengxu.hedge_grid_view._hedge_form",return_value=(
            True,"2603.TW","00632R.TW",START,END,HEDGE,POLICY,(7,(0.1425,0.3,0.05)),None,False,None,False
        )), patch("zhengxu.hedge_grid_view.read_hedge_grid_history",return_value=history), patch(
            "zhengxu.hedge_grid_view.render_hedge_grid_ai"
        ) as ai:
            app = AppTest.from_function(render_app).run()
        self.assertFalse(app.exception)
        self.assertFalse(any("僅供歷史觀察" in item.value for item in app.warning))
        self.assertTrue(any("研究工作流" in button.label for button in app.button))
        ai.assert_called_once()


if __name__ == "__main__":
    unittest.main()
