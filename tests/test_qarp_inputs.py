from datetime import datetime, timezone
from unittest import TestCase

import pandas as pd

from zhengxu.qarp import read_qarp_inputs
from zhengxu.radar_scan import evaluate_radar_scan
from zhengxu.radars import filter_radar_matches, qarp_scan_summary


CUTOFF = datetime(2026, 12, 15, tzinfo=timezone.utc)


def statement(columns, **rows):
    return pd.DataFrame(rows, index=pd.to_datetime(columns)).T


class VendorTicker:
    def __init__(self, *, info=None, quarterly=None, annual=None, income=None, dividends=None, cap=None):
        self.info = info or {}
        self.quarterly_cashflow = quarterly
        self.cashflow = annual
        self.income_stmt = income
        self.fast_info = {"market_cap": cap}
        self._dividends = dividends

    def get_dividends(self, *, period):
        return self._dividends


class QarpInputsTest(TestCase):
    def test_live_provider_ratio_and_scan_use_same_gate(self):
        vendor = VendorTicker(info={"freeCashflow": 35, "marketCap": 1000, "trailingPegRatio": 1.25})
        result = read_qarp_inputs(vendor, vendor.info, now=CUTOFF)
        self.assertAlmostEqual(result.cash_flow_yield.value, 3.5)
        self.assertEqual(result.peg.value, 1.25)
        self.assertIn("trailingPegRatio", result.peg.source)
        self.assertIn("來源未提供", result.peg.detail())
        history = pd.DataFrame({"Close": [100.], "Volume": [1000.]},
                               index=pd.DatetimeIndex(["2026-12-14"]))
        scan = evaluate_radar_scan("2603.TW", "1日", history, {}, vendor,
                                   (False, False, True), now=CUTOFF.timestamp())
        self.assertEqual(scan.evidence.checks[2], "達條件")
        self.assertIn("trailingPegRatio", scan.sources["qarp"])

    def test_cashflow_like_for_like_and_annual_peg(self):
        cash = statement(["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"],
                         **{"Operating Cash Flow": [100, 100, 100, 100],
                            "Capital Expenditure": [-25, -25, -25, -25]})
        income = statement(["2025-12-31", "2024-12-31"], **{"Diluted EPS": [5., 4.]})
        vendor = VendorTicker(info={"trailingPE": 25, "earningsGrowth": .01}, quarterly=cash,
                              income=income, cap=2000)
        got = read_qarp_inputs(vendor, vendor.info, now=CUTOFF)
        self.assertEqual(got.cash_flow.value, 300)
        self.assertEqual(got.cash_flow_yield.value, 15)
        self.assertEqual(got.peg.value, 1)
        self.assertIn("2025-12-31 至 2026-09-30", got.cash_flow.period)
        self.assertIn("2024-12-31 至 2025-12-31", got.peg.period)

    def test_misaligned_quarters_and_future_statement_do_not_backfill(self):
        cash = statement(["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"],
                         **{"Operating Cash Flow": [100, 100, 100, 100, None],
                            "Capital Expenditure": [None, -20, -20, -20, -20]})
        annual = statement(["2026-12-31", "2025-12-31", "2024-12-31"],
                           **{"Operating Cash Flow": [999, 350, 310],
                              "Capital Expenditure": [-30, -80, -80]})
        vendor = VendorTicker(info={"marketCap": 1000, "trailingPE": 12, "earningsGrowth": 5},
                              quarterly=cash, annual=annual)
        got = read_qarp_inputs(vendor, vendor.info, now=CUTOFF)
        self.assertEqual(got.cash_flow.value, 270)
        self.assertEqual(got.cash_flow.period, "2025-12-31")
        self.assertIsNone(got.peg.value)
        self.assertIn("年度 EPS", got.peg.source)
        annual.iloc[1, 1] = float("nan")
        got = read_qarp_inputs(vendor, vendor.info, now=CUTOFF)
        self.assertEqual(got.cash_flow.value, 230)
        self.assertEqual(got.cash_flow.period, "2024-12-31")

    def test_bad_cashflow_and_incommensurate_currency_are_not_eligible(self):
        vendor = VendorTicker(info={"freeCashflow": 100, "marketCap": 300,
                                    "currency": "USD", "financialCurrency": "TWD",
                                    "pegRatio": -1, "trailingPegRatio": float("inf")})
        got = read_qarp_inputs(vendor, vendor.info, now=CUTOFF)
        self.assertIsNone(got.cash_flow_yield.value)
        self.assertIn("幣別不同", got.cash_flow_yield.source)
        self.assertIsNone(got.peg.value)
        self.assertIn("trailingPE", got.peg.source)

    def test_non_positive_annual_growth_is_not_a_passing_peg(self):
        income = statement(["2025-12-31", "2024-12-31"], **{"Diluted EPS": [3., 4.]})
        vendor = VendorTicker(info={"trailingPE": 12}, income=income)
        got = read_qarp_inputs(vendor, vendor.info, now=CUTOFF)
        self.assertIsNone(got.peg.value)
        self.assertIn("不適用", got.peg.source)
        self.assertIn("營業現金流／資本支出", got.cash_flow_yield.source)
        self.assertIn("缺有效正值市值", got.cash_flow_yield.source)

    def test_dividend_yield_uses_price_cutoff_without_pretending_zero(self):
        dividends = pd.Series([1., 3., 50.], index=pd.to_datetime(
            ["2025-12-01", "2026-06-15", "2026-12-19"]).tz_localize("Asia/Taipei"),
            name="Dividends")
        vendor = VendorTicker(dividends=dividends)
        got = read_qarp_inputs(vendor, {}, now=CUTOFF, price=100, price_day="2026-12-15",
                               include_dividend=True)
        self.assertEqual(got.dividend_yield.value, 3)
        self.assertIn("2026-06-15", got.dividend_yield.source)
        got = read_qarp_inputs(VendorTicker(), {}, price=100, price_day="2026-12-15",
                               include_dividend=True)
        self.assertIsNone(got.dividend_yield.value)
        self.assertIn("不能視為零", got.dividend_yield.source)

    def test_matches_near_misses_and_incomplete_stay_separate(self):
        rows = pd.DataFrame([
            {"股票代碼":"PASS", "股票名稱":"達標", "fcf_raw":2.5, "本益成長比(PEG)":1.5, "gvi_raw":.3},
            {"股票代碼":"NEAR", "股票名稱":"差一點", "fcf_raw":2.4, "本益成長比(PEG)":1.6, "gvi_raw":.3},
            {"股票代碼":"MISS", "股票名稱":"不齊全", "fcf_raw":3.41, "本益成長比(PEG)":None,
             "gvi_raw":.3, "QARP 資料說明":"缺連續年度 EPS"},
            {"股票代碼":"GVI", "股票名稱":"無 GVI", "fcf_raw":8, "本益成長比(PEG)":1.1, "gvi_raw":None},
            {"股票代碼":"GLOW", "股票名稱":"GVI 未達", "fcf_raw":2.48, "本益成長比(PEG)":1.4, "gvi_raw":.1},
        ])
        symbols = [*rows["股票代碼"], "ABSENT"]
        actual = filter_radar_matches(rows, True, False, True)
        self.assertEqual(list(actual["股票代碼"]), ["PASS"])
        overview = qarp_scan_summary(rows, symbols, gvi=True, momentum=False)
        self.assertEqual(overview["total"], 6)
        self.assertEqual(overview["complete"], 4)
        self.assertEqual(overview["missing"], ["ABSENT", "MISS"])
        self.assertEqual(overview["other_gates_missing"], ["GVI"])
        self.assertEqual([x["股票代碼"] for x in overview["near"]], ["NEAR"])
        self.assertEqual(overview["near"][0]["距 2.5% 尚差"], "0.10 個百分點")
        self.assertIn({"股票代碼":"MISS", "原因":"缺連續年度 EPS"}, overview["exclusions"])
