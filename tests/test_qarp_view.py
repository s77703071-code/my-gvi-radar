from unittest import TestCase

from streamlit.testing.v1 import AppTest


SCANNER = '''
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch
import pandas as pd
import streamlit as st
from zhengxu import radar_view as view

features = {
    "2603.TW": {"freeCashflow":23, "marketCap":1000, "trailingPegRatio":1.55},
    "2207.TW": {"freeCashflow":39, "marketCap":1000},
}
history = pd.DataFrame({"Close":[100.], "Volume":[500]}, index=pd.DatetimeIndex(["2026-12-14"]))
with ExitStack() as stack:
    for name in ("render_edgar_financials", "render_taiwan_financials", "render_taiwan_valuation_history",
                 "render_radar_watches", "signature_save_to_db"):
        stack.enter_context(patch.object(view, name, lambda *a, **k: None))
    stack.enter_context(patch.object(view, "AUTO_TW_UNIVERSE", tuple(features)))
    stack.enter_context(patch.object(view, "TaiwanRadarBooks", lambda:SimpleNamespace(read=lambda *a:(None, "fixture: 無財報"))))
    stack.enter_context(patch.object(view, "calculate_chip_and_backtest", lambda *a: (history, "資料不足", None)))
    stack.enter_context(patch.object(view, "sqlite3", SimpleNamespace(connect=lambda *_:SimpleNamespace(close=lambda:None))))
    stack.enter_context(patch.object(view.pd, "read_sql_query", lambda *a:pd.DataFrame()))
    stack.enter_context(patch.object(view.yf, "download", lambda *a, **kw:history))
    stack.enter_context(patch.object(view.yf, "Ticker", lambda symbol:SimpleNamespace(info=features[symbol])))
    view.render_radar(lambda *a: None, {"p":"1mo","i":"1d"}, "專業", "1日")
'''


class QarpViewTest(TestCase):
    def test_scan_with_cache_outage_shows_near_miss_and_missing_reasons_on_rerun(self):
        app = AppTest.from_string(SCANNER).run()
        self.assertFalse(app.exception)
        psychology = next(item.value for item in app.info if "三核心的市場心理讀法" in item.value)
        self.assertIn("現金流與估值（QARP）：", psychology)
        self.assertNotIn("**", psychology)
        app.checkbox(key="strat_gvi_check").uncheck()
        app.checkbox(key="strat_qarp_check").check()
        button = next(w for w in app.button if "掃描台股核心名單" in w.label)
        button.click().run()
        for run in (app, app.run()):
            self.assertFalse(run.exception)
            self.assertTrue(any("不代表整個掃描母體皆未達門檻" in w.value for w in run.info))
            self.assertTrue(any("QARP 可用資料：1／2" in w.value for w in run.caption))
            self.assertTrue(any("接近 QARP 門檻（仍未入選）" in w.value for w in run.caption))
            near = next(w.value for w in run.dataframe if "距 2.5% 尚差" in w.value.columns)
            self.assertEqual(near["股票代碼"].tolist(), ["2603.TW"])
            missing = next(w.value for w in run.dataframe if "原因" in w.value.columns and "股票代碼" in w.value.columns)
            self.assertEqual(missing["股票代碼"].tolist(), ["2207.TW"])
            self.assertIn("trailingPE", missing.iloc[0]["原因"])
            self.assertTrue(any("掃描母體（去重） 2 檔" in w.value for w in run.caption))
            audit = next(w.value for w in run.dataframe if "來源警示" in w.value.columns)
            self.assertEqual(dict(zip(audit["代碼"], audit["狀態"])), {
                "2603.TW": "未達門檻", "2207.TW": "資料不足",
            })


    def test_changing_selected_factor_hides_previous_result_until_scanned(self):
        app = AppTest.from_string(SCANNER).run()
        app.checkbox(key="strat_gvi_check").uncheck()
        app.checkbox(key="strat_qarp_check").check()
        next(w for w in app.button if "掃描台股核心名單" in w.label).click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("掃描母體（去重） 2 檔" in w.value for w in app.caption))
        app.checkbox(key="strat_gvi_check").check().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("不顯示舊結果或舊證據" in w.value for w in app.info))
        self.assertFalse(any("掃描母體（去重） 2 檔" in w.value for w in app.caption))
        next(w for w in app.button if "掃描台股核心名單" in w.label).click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("掃描母體（去重） 2 檔" in w.value for w in app.caption))
        self.assertFalse(any("不顯示舊結果或舊證據" in w.value for w in app.info))

    def test_budget_skips_untouched_ticker_and_clearly_labels_partial_result(self):
        paced = SCANNER.replace(
            '    view.render_radar',
            '    timestamps = iter((0.0, 1.0, 46.0))\n'
            '    stack.enter_context(patch.object(view, "monotonic", lambda:next(timestamps)))\n'
            '    view.render_radar',
        )
        app = AppTest.from_string(paced).run()
        app.checkbox(key="strat_gvi_check").uncheck()
        app.checkbox(key="strat_qarp_check").check()
        next(w for w in app.button if "掃描台股核心名單" in w.label).click().run()
        for run in (app, app.run()):
            self.assertFalse(run.exception)
            self.assertTrue(any("只完成部分掃描：1 檔" in w.value for w in run.warning))
            audit = next(w.value for w in run.dataframe if "來源警示" in w.value.columns)
            self.assertEqual(audit.loc[audit["代碼"] == "2207.TW", "狀態"].iloc[0], "未完成掃描")
            self.assertIn("尚未讀取", audit.loc[audit["代碼"] == "2207.TW", "原因"].iloc[0])
