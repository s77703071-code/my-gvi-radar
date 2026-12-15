from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from zhengxu import market_data as module


def frame(values, source=module.TAIEX_SOURCE):
    result = pd.DataFrame({"Close": values}, index=pd.date_range("2026-12-10", periods=len(values)))
    result.attrs["quote_source"] = source
    result.attrs["quote_retrieved_at"] = pd.Timestamp("2026-12-11 16:00", tz="Asia/Taipei")
    return result


class IndexConsistency(TestCase):
    def test_ten_reruns_never_mix_yahoo_taiex_or_same_date_conflict(self):
        pool = [frame([38880.12, 36814.39]), frame([38880.12, 23812.62], "Yahoo Finance 日線"),
                frame([38880.12, 36777.00]), None] * 3
        with patch.object(module.st, "session_state", {}), patch.object(
            module, "_fetch_market_index_history", side_effect=pool
        ):
            for turn in range(10):
                history = module._market_index_history("^TWII")
                values = module._market_overview_snapshots(histories={"^TWII": history})
                self.assertEqual(values["台灣加權"][0], float(history.Close.iloc[-1]))
                self.assertEqual(values["台灣加權"][0], 36814.39)
                if turn % 4 == 2:
                    self.assertIn("同一資料日", history.attrs["quote_warning"])

    def test_large_two_source_verified_change_is_not_silently_removed(self):
        with patch.object(module.st, "session_state", {}), patch.object(
            module, "_fetch_market_index_history", return_value=frame([100, 85])
        ):
            history = module._market_index_history("^TWII")
        self.assertEqual(history.Close.iloc[-1], 85)
        self.assertIn("-15.00%", history.attrs["quote_warning"])
        self.assertIn("取得 2026-12-11 16:00", module.market_index_caption(
            history.index[-1], history.attrs, source=module.TAIEX_SOURCE))
