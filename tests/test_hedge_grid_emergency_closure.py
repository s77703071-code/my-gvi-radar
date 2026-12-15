"""The 2026-07-10 Taiwan closure is not a missing price or a dividend."""

from datetime import date
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from zhengxu.backtest_actions import normalize_action_history
from zhengxu.backtest_calendar import completed_session_dates
from zhengxu.hedge_grid_history import HedgeGridHistoryUnavailable, read_hedge_grid_history
from zhengxu.taiwan_holidays import VERIFIED_EMERGENCY_CLOSURES, read_twse_calendar


class TyphoonClosureTest(unittest.TestCase):
    def test_reported_range_reconciles_without_treating_other_dates_as_holidays(self):
        start, end, closure = date(2026,3,23), date(2026,12,14), date(2026,7,10)
        # Isolate the regression: this fixture represents an available annual
        # report that does not enumerate the separately announced shutdown.
        response = Mock(status_code=200, url="https://www.twse.com.tw/annual-schedule")
        response.json.return_value = {}
        with patch("zhengxu.taiwan_holidays.requests.get", return_value=response), patch(
            "zhengxu.taiwan_holidays.parse_twse_calendar", return_value=(set(), set())
        ):
            closed, settlements, sources = read_twse_calendar(start,end)
            short, _, early_sources = read_twse_calendar(start,date(2026,6,30))
        self.assertEqual(closed,[closure,date(2026,10,23)])
        self.assertEqual(settlements,[])
        self.assertTrue(set(VERIFIED_EMERGENCY_CLOSURES[closure]).issubset(sources))
        self.assertEqual(short,[])
        self.assertEqual(early_sources,[response.url])
        observed_at = "2026-12-15T01:00:00Z"
        dates = completed_session_dates(start,end,"XTAI",observed_at=observed_at)
        wanted = completed_session_dates(start,end,"XTAI",observed_at=observed_at,closed_dates=closed)
        provider = pd.DataFrame({
            "Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Adj Close": 100.0,
            "Volume": 500_000, "Dividends": 0.0, "Stock Splits": 0.0,
        },index=dates.drop(pd.DatetimeIndex(closed),errors="ignore"))
        self.assertNotIn(pd.Timestamp(closure), wanted)
        self.assertTrue(normalize_action_history(provider,wanted).index.equals(wanted))
        # Nearby real session(s) must not be silently removed.
        genuine = pd.Timestamp("2026-07-13")
        with self.assertRaisesRegex(ValueError,"缺少交易日：2026-07-13"):
            normalize_action_history(provider.drop(genuine),wanted)


    def test_zero_volume_carry_on_verified_closure_and_missing_benchmark_are_removed(self):
        start,end = date(2026,3,23),date(2026,12,14)
        closed = tuple(VERIFIED_EMERGENCY_CLOSURES)
        october = pd.Timestamp("2026-10-23")
        observed = "2026-12-15T01:00:00Z"
        sessions = completed_session_dates(start,end,"XTAI",observed_at=observed,closed_dates=closed)
        feed_index = sessions.union(pd.DatetimeIndex([october]))
        bars = pd.DataFrame({"Open":100.0,"High":101.0,"Low":99.0,"Close":100.0,"Adj Close":100.0,
                             "Volume":500_000,"Dividends":0.0,"Stock Splits":0.0}, index=feed_index)
        bars.loc[october,["High","Low","Volume"]] = [100.0,100.0,0]
        market = pd.Series(20000.0,index=feed_index)
        market.loc[october] = None

        def run():
            return read_hedge_grid_history("2603.TW","00632R.TW",start,end,observed_at=observed,
                read_assets=lambda *_: bars, read_index=lambda *_: market,
                read_closures=lambda *_: (closed,()))
        self.assertTrue(run().market.index.equals(sessions))
        self.assertTrue(run().histories["2603.TW"].index.equals(sessions))
        market.loc[october] = 19999.0
        with self.assertRaisesRegex(HedgeGridHistoryUnavailable,"額外：2026-10-23"):
            run()
        market.loc[october] = None
        bars.loc[october,"Volume"] = 1
        with self.assertRaisesRegex(HedgeGridHistoryUnavailable,"非預期交易日：2026-10-23"):
            run()
        bars.loc[october,["Volume","Dividends"]] = [0,2.5]
        with self.assertRaisesRegex(HedgeGridHistoryUnavailable,"現金分配：2026-10-23"):
            run()


if __name__ == "__main__":
    unittest.main()
