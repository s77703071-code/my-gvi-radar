"""Network-free checks for company-event dates and price-only research."""

from datetime import date
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu.backtest_actions import normalize_action_history, normalize_price_only_history
from zhengxu.grid_market_regime import GridMarketPolicy
from zhengxu.hedge_grid_evidence import capture_hedge_grid
from zhengxu.hedge_grid_history import HedgeGridHistoryUnavailable, read_hedge_grid_history
from zhengxu.hedge_grid_study import HedgeGridPlan

DAYS = pd.bdate_range("2026-03-23", "2026-12-14")
START, END = DAYS[0].date(), DAYS[-1].date()
WEEKEND = pd.Timestamp("2026-07-04")
TAIPEI = "Asia/Taipei"
HEDGE = HedgeGridPlan("fixed", 100000, 20000, 0.15, (5,10,15), (10,25,40,50), 25, 60, 0.3)
POLICY = GridMarketPolicy(10,60,2.0,5.0,25.0,60.0,7.0,frozenset({"range"}))


def vendor_frame():
    close = 100 + 5*np.sin(np.arange(len(DAYS))/10)
    return pd.DataFrame({
        "Open": close, "High": close+1, "Low": close-1, "Close": close, "Adj Close": close,
        "Volume": 500_000, "Dividends": 0.0, "Stock Splits": 0.0,
    }, index=DAYS.tz_localize(TAIPEI))


def extra_row(dividend):
    frame = vendor_frame()
    frame.loc[WEEKEND.tz_localize(TAIPEI), ["Volume","Dividends","Stock Splits"]] = [0,dividend,0]
    return frame.sort_index()


def study(frame, *, price_only=False, primary="2603.TW"):
    return read_hedge_grid_history(
        primary,"00632R.TW",START,END,price_only=price_only,observed_at="2026-12-15T01:00Z",
        read_assets=lambda symbol,*_: frame if symbol==primary else vendor_frame(),
        read_sessions=lambda *_,**kw: DAYS, read_closures=lambda *_: ((),()),
        read_index=lambda *_: pd.Series(np.linspace(20000, 18800, len(DAYS)), index=DAYS),
    )


def render_app():
    from zhengxu.hedge_grid_view import render_hedge_grid
    render_hedge_grid({"id": 1}, "2603.TW")


class HedgeEventChecks(unittest.TestCase):
    def test_nontrading_placeholder_has_no_effect_on_strict_history(self):
        normal = study(vendor_frame())
        repaired = study(extra_row(0))
        pd.testing.assert_frame_equal(normal.histories["2603.TW"],repaired.histories["2603.TW"],check_dtype=False,check_freq=False)
        self.assertEqual(normal.digests,repaired.digests)

    def test_event_saturday_errors_with_symbol_date_and_amount_but_can_run_prices(self):
        frame = extra_row(2.5)
        with self.assertRaisesRegex(HedgeGridHistoryUnavailable,r"2603\.TW.*2026-07-04.*現金分配：2026-07-04 \(2\.5\)"):
            study(frame)
        raw = study(frame, price_only=True)
        self.assertTrue(raw.price_only)
        self.assertEqual(raw.histories["2603.TW"]["Dividends"].sum(),0)
        self.assertTrue(raw.histories["2603.TW"].index.equals(DAYS))
        with self.assertRaisesRegex(ValueError,"不能建立已核對"):
            capture_hedge_grid(raw,None,None,None,None,None,None,None,None)

    def test_true_ex_date_stays_on_its_exact_session(self):
        frame = vendor_frame()
        day = pd.Timestamp("2026-07-06",tz=TAIPEI)
        dividend = 2
        prev = frame.loc[:day,"Close"].iloc[-2]
        frame.loc[frame.index < day,"Adj Close"] *= 1-dividend/prev
        frame.loc[day,"Dividends"] = dividend
        result = normalize_action_history(frame,DAYS)
        self.assertEqual(result.loc["2026-07-06","Dividends"],dividend)
        frame.loc[day,"Dividends"] = 3
        with self.assertRaisesRegex(ValueError,r"股息.*2026-07-06"):
            normalize_action_history(frame,DAYS)

    def test_price_only_does_not_invent_missing_bars_or_drop_quotes_on_extra_dates(self):
        with self.assertRaisesRegex(ValueError,"缺少交易日：2026-07-06"):
            normalize_price_only_history(vendor_frame().drop(pd.Timestamp("2026-07-06",tz=TAIPEI)),DAYS)
        frame = extra_row(2.5)
        frame.loc[WEEKEND.tz_localize(TAIPEI),"Close"] = 100
        with self.assertRaisesRegex(ValueError,"非預期交易日：2026-07-04"):
            normalize_price_only_history(frame,DAYS)

    def test_price_only_displays_real_comparison_but_no_evidence_controls(self):
        with patch("zhengxu.hedge_grid_view._hedge_form", return_value=(
            True, "2603.TW", "00632R.TW", START, END, HEDGE, POLICY, (7,(0.1425,0.3,0.05)), None,
            False, None, True
        )), patch("zhengxu.hedge_grid_view.read_hedge_grid_history", return_value=study(extra_row(2.5),price_only=True)):
            app = AppTest.from_function(render_app).run()
        self.assertEqual(len(app.exception),0)
        self.assertTrue(any("僅價格試算" in item.value and "這不是總報酬" in item.value for item in app.warning))
        self.assertGreater(len(app.dataframe),0)
        self.assertTrue(app.dataframe[0].value["現金分配權益"].eq("未納入").all())
        self.assertEqual(len(app.get("download_button")),0)
        self.assertFalse(any("研究工作流" in item.label for item in app.button))


if __name__ == "__main__":
    unittest.main()
