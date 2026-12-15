"""Date-specific diagnostics without filling unverified boundary rows."""
import unittest
import pandas as pd
from zhengxu.hedge_grid_twse import ACTION_FIELDS, OHLCV, VENDOR_PRICE_FIELDS, prepare_gap_rows


class BoundaryDiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.dates = pd.bdate_range("2026-12-07", "2026-12-15")
        self.bars = pd.DataFrame(100.0,index=self.dates,columns=[*OHLCV,"Adj Close",*ACTION_FIELDS])
        self.bars[list(ACTION_FIELDS)] = 0

    def test_terminal_blank_fails_with_date(self):
        self.bars.loc[self.dates[-1],VENDOR_PRICE_FIELDS] = None
        with self.assertRaisesRegex(ValueError,"端點.*2026-12-15.*兩側"):
            prepare_gap_rows(self.bars,self.dates)

    def test_partial_row_is_not_fillable(self):
        self.bars.loc[self.dates[1],"Adj Close"] = None
        with self.assertRaisesRegex(ValueError,"部分價位.*2026-12-08"):
            prepare_gap_rows(self.bars,self.dates)

    def test_internal_blank_still_uses_existing_reconciliation(self):
        self.bars.loc[self.dates[1],VENDOR_PRICE_FIELDS + ["Volume"]] = None
        _,_,missing,witness,_ = prepare_gap_rows(self.bars,self.dates)
        self.assertEqual(tuple(missing),(self.dates[1],))
        self.assertEqual(witness,{self.dates[0],self.dates[2]})
