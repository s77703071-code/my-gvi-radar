from datetime import date
from unittest import TestCase

import pandas as pd

from zhengxu.hedge_grid_history import HedgeGridHistoryUnavailable, read_hedge_grid_history


class HedgeLegDiagnostics(TestCase):
    def test_otc_report_failure_keeps_market_month_and_correct_leg_even_in_price_only(self):
        dates = pd.bdate_range("2026-07-01",periods=88)
        bars = pd.DataFrame({
            "Open": 100., "High": 100., "Low": 100., "Close": 100.,
            "Adj Close": 100., "Volume": 1000, "Dividends": 0., "Stock Splits": 0.,
        },index=dates)
        for main,hedge,basket,role in (
            ("3293.TWO","2330.TW",(),"主要標的"),
            ("2330.TW","3293.TWO",(),"避險標的"),
            ("2330.TW","00632R.TW",("3293.TWO",),"投資組合成分"),
            ("2330.TW","3293.TWO",("3293.TWO",),"避險標的／投資組合成分"),
        ):
            for price_only in (False,True):
                def unavailable(month, code=None):
                    self.assertEqual(month,date(2026,7,1))
                    raise ValueError("櫃買中心 2026-07 月的市場交易日無法核對：HTTP 530。")
                with self.subTest(role=role,price_only=price_only):
                    with self.assertRaisesRegex(HedgeGridHistoryUnavailable,
                                                f"{role} 3293.TWO.*櫃買中心 2026-07.*HTTP 530"):
                        read_hedge_grid_history(main,hedge,dates[0].date(),dates[-1].date(),
                            portfolio_symbols=basket, observed_at="2026-12-16T15:00:00Z",
                            read_sessions=lambda *a,**kw: dates, read_closures=lambda *a: ((),()),
                            read_assets=lambda *a: bars, read_otc_month=unavailable, price_only=price_only)
