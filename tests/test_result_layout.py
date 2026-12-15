from datetime import date
from unittest import TestCase

import pandas as pd
from streamlit.testing.v1 import AppTest

from test_qarp_view import SCANNER
from zhengxu.result_layout import display_iso_date, with_display_dates


class ResultLayoutTests(TestCase):
    def test_formats_known_exchange_dates_on_copy_only(self):
        self.assertEqual(display_iso_date(date(2026, 12, 15)), "2026-12-15")
        for raw in ("20261215", 20261215, "1151215", "115/12/15", "民國115年12月15日",
                    "2026-12-15T23:59:00+08:00", "2026/12/15"):
            self.assertEqual(display_iso_date(raw), "2026-12-15", raw)
        self.assertEqual(display_iso_date("1150230"), "待核對（原始值：1150230）")
        self.assertEqual(display_iso_date(pd.NaT), "待核對")
        data = pd.DataFrame({"資料日":["1151215"], "既有時間":["2026-12-15T09:30:00+08:00"]})
        got = with_display_dates(data, ("資料日",))
        self.assertEqual(data.iloc[0]["資料日"], "1151215")
        self.assertEqual(got.iloc[0]["資料日"], "2026-12-15")
        self.assertEqual(got.iloc[0]["既有時間"], data.iloc[0]["既有時間"])

    def test_radar_compact_and_full_same_candidate_and_new_run_resets_result_key(self):
        app = AppTest.from_string(
            SCANNER.replace('"freeCashflow":23, "marketCap":1000, "trailingPegRatio":1.55',
                            '"freeCashflow":40, "marketCap":1000, "trailingPegRatio":1.2')
            .replace('view.render_radar(lambda *a: None,',
                     'view.render_radar(lambda ticker, name, key: st.text(f"研究入口：{ticker}"),')
        ).run()
        self.assertFalse(app.exception)
        app.checkbox(key="strat_gvi_check").uncheck()
        app.checkbox(key="strat_qarp_check").check()
        next(w for w in app.button if "掃描台股核心名單" in w.label).click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.radio(key="stock_screen_results_layout").value, "重點卡片")
        self.assertIn("2603.TW", app.selectbox(key="stock_screen_result_card:1").options[0])
        self.assertTrue(any(item.value == "研究入口：2603.TW" for item in app.text))
        self.assertTrue(any(item.value == "行情日期：2026-12-14" for item in app.text))
        self.assertTrue(any("價格依據：Yahoo Finance K 棒收盤" in item.value for item in app.text))
        self.assertFalse(any("策略評分" in widget.value.columns for widget in app.dataframe))
        app.radio(key="stock_screen_results_layout").set_value("完整表格").run()
        self.assertFalse(app.exception)
        table = next(widget.value for widget in app.dataframe if "策略評分" in widget.value.columns)
        self.assertEqual(table["股票代碼"].tolist(), ["2603.TW"])
        self.assertEqual(table["行情日期"].tolist(), ["2026-12-14"])
        self.assertIn("研究價格", table)
        self.assertNotIn("目前股價", table)
        app.radio(key="stock_screen_results_layout").set_value("重點卡片").run()
        next(w for w in app.button if "掃描台股核心名單" in w.label).click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="stock_screen_result_card:2").value, 0)

    def test_top10_compact_preserves_display_action_and_raw_source_dates(self):
        script = """
from unittest.mock import patch
import pandas as pd
import streamlit as st
from zhengxu import rankings_view as view
trade = pd.DataFrame({"股票代碼":["3293", "2603"], "股票名稱":["A", "B"], "市場":["上櫃", "上市"],
                      "資料日期":["1151215", "20261214"]})
for name in ("外資", "投信", "自營商"):
    for field in ("買進", "賣出", "買賣超"):
        trade[f"{name}{field}佔股本比(%)"] = [0.42, 0.21]
streak = pd.DataFrame({"股票代碼":["3293"], "股票名稱":["A"], "市場":["上櫃"],
                       "榜單類型":["B"], "連續已記錄快照數":[2], "起始快照日":["1151214"],
                       "最近快照日":["20261215"], "本次資料日期":["1151215"], "佔股本比(%)":[.42]})
def save(rows):
    raise AssertionError("Loading or browsing must not save")
with patch.object(view, "fetch_institutional_market_data", lambda: ({}, {}, ())), \\
     patch.object(view, "build_institutional_rankings", lambda trades,shares:trade.copy()), \\
     patch.object(view, "load_institutional_top10_consecutive_appearances", lambda *a:streak.copy()), \\
     patch.object(view, "save_institutional_top10_snapshot", save):
    view.render_rankings(lambda ticker, name, key: st.text(f"研究入口：{ticker}"), {"id": 1})
"""
        app = AppTest.from_string(script).run()
        app.button(key="load_inst_top10").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.radio(key="inst_top10_layout").value, "重點卡片")
        self.assertTrue(any(item.value == "資料日期：2026-12-15" for item in app.text))
        self.assertTrue(any(item.value == "起始快照日：2026-12-14" for item in app.text))
        self.assertTrue(any(item.value == "研究入口：3293.TWO" for item in app.text))
        self.assertFalse(app.dataframe)
        app.radio(key="inst_top10_layout").set_value("完整表格").run()
        self.assertFalse(app.exception)
        dates = next(widget.value for widget in app.dataframe if "資料日期" in widget.value.columns)
        self.assertEqual(dates["資料日期"].tolist(), ["2026-12-15", "2026-12-14"])
