"""Run the real Streamlit application/navigation with isolated market and account I/O."""

from contextlib import ExitStack
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd
from requests.exceptions import ReadTimeout
from streamlit.delta_generator import DeltaGenerator
from streamlit.testing.v1 import AppTest

from zhengxu import account_watchlist, application, market_data, panel, radar_view, rankings_view
from zhengxu.module_registry import RADAR_DISPLAY_NAME


SCRIPT = "from zhengxu.application import run\nrun()"
ACCOUNT = {"id": 17, "supabase_user_id": "00000000-0000-0000-0000-000000000017"}
SAVED = ("2603.TW", "2207.TW", "3293.TWO", "2330.TW") + ("",) * 8
RAW = "HTTPSConnectionPool(host='www.tpex.org.tw', port=443): Read timed out. (read timeout=12)"


def nav(app, label):
    return next(b for b in app.button if b.label == label and b.key.startswith("workbench_menu_")).click().run()


class QAActualRoutes(TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        for label, replacement in {
            "init_db": Mock(), "render_account_gate": Mock(return_value=ACCOUNT),
            "read_access": Mock(return_value={}), "_render_investment_workbench": Mock(),
        }.items():
            self.stack.enter_context(patch.object(application, label, replacement))

    def test_version_mismatch_stops_before_login_even_after_rerun(self):
        app = AppTest.from_string(SCRIPT)
        app.query_params["version"] = "1"
        db = application.init_db
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.code[0].value, application._STARTUP_SOURCE)
        self.assertEqual(db.call_count, 1)
        with patch.object(application, "source_fingerprint", return_value="new checkout"):
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual([c.value for c in app.code], [application._STARTUP_SOURCE, "new checkout"])
        self.assertTrue(any("本次不開放操作" in e.value for e in app.error))
        self.assertEqual(db.call_count, 1)

    def test_radar_watchlist_widgets_and_confirm_before_cloud_write(self):
        self.stack.enter_context(patch.dict("os.environ", {"GVI_ACCOUNT_WATCHLIST": "1"}))
        self.stack.enter_context(patch.object(account_watchlist, "read_watchlist", return_value=(3, SAVED)))
        saves = self.stack.enter_context(patch.object(account_watchlist, "save_watchlist",
                                                       side_effect=lambda account, codes, rev: (rev + 1, codes)))
        self.stack.enter_context(patch.object(panel, "_render_market_overview"))
        app = nav(AppTest.from_string(SCRIPT).run(), RADAR_DISPLAY_NAME)
        self.assertFalse(app.exception)
        for code in ("ABCD", "9999.TW"):
            app.text_input(key="trader_watch_ticker_5").set_value(code).run()
            self.assertFalse(app.exception)
            self.assertTrue(any(code in item.value for item in app.warning))
            self.assertTrue(app.button(key="trader_watchlist_save").disabled)
            self.assertTrue(any("草稿可掃描 5 檔" in item.value and "雲端已儲存 4 檔" in item.value
                                for item in app.caption))
        for slot in (5, 4, 3, 2, 1):
            app.text_input(key=f"trader_watch_ticker_{slot}").set_value("").run()
            remaining = slot - 1
            self.assertTrue(any(f"草稿可掃描 {remaining} 檔" in item.value and "雲端已儲存 4 檔" in item.value
                                for item in app.caption))
        self.assertTrue(app.button(key="trader_watchlist_save").disabled)
        confirm = next(w for w in app.checkbox if w.label == "確認清空我的雲端自選股")
        confirm.check().run()
        app.checkbox(key=confirm.key).uncheck().run()
        saves.assert_not_called()
        self.assertTrue(app.button(key="trader_watchlist_save").disabled)
        app.checkbox(key=confirm.key).check().run()
        app.button(key="trader_watchlist_save").click().run()
        saves.assert_called_once_with(ACCOUNT, ("",) * 12, 3)
        self.assertTrue(any("雲端已儲存 0 檔" in item.value for item in app.caption))

    def test_radar_core_and_custom_emit_progress_before_source_wait(self):
        self.stack.enter_context(patch.object(panel, "_render_market_overview"))
        self.stack.enter_context(patch.object(radar_view, "AUTO_TW_UNIVERSE", SAVED[:2]))
        self.stack.enter_context(patch.object(radar_view, "DB_FILE", ":memory:"))
        self.stack.enter_context(patch.object(radar_view, "calculate_chip_and_backtest", return_value=(None, "資料不足", None)))
        self.stack.enter_context(patch.object(radar_view.yf, "Ticker", lambda *_: SimpleNamespace(info={})))
        self.stack.enter_context(patch.object(radar_view.yf, "download", return_value=pd.DataFrame()))
        real_progress = DeltaGenerator.progress
        updates = []

        def progress(dg, value, text=None, **kwargs):
            updates.append(text)
            return real_progress(dg, value, text=text, **kwargs)

        def provider(symbol, **kwargs):
            self.assertIn("準備掃描", updates[0])
            self.assertIn(f"· {symbol}", updates[-1])
            return {}

        self.stack.enter_context(patch.object(DeltaGenerator, "progress", progress))
        read = self.stack.enter_context(patch.object(radar_view, "signature_save_to_db", side_effect=provider))
        app = nav(AppTest.from_string(SCRIPT).run(), RADAR_DISPLAY_NAME)
        for name, expected in (("掃描台股核心名單", 2), ("掃描自訂觀察名單", 1)):
            if expected == 1:
                for slot in range(1, 13):
                    app.text_input(key=f"trader_watch_ticker_{slot}").set_value("2603.TW" if slot == 1 else "")
                app.run()
            updates.clear()
            read.reset_mock()
            next(w for w in app.button if name in w.label).click().run()
            self.assertFalse(app.exception)
            self.assertEqual(read.call_count, expected)
            self.assertEqual(len(updates), expected + 2)
            self.assertIn(f"已嘗試 {expected}/{expected} 檔", updates[-1])
            self.assertTrue(any(f"掃描母體（去重） {expected} 檔" in x.value for x in app.caption))

    def test_top10_both_tpex_timeouts_leave_listed_rows_available(self):
        def provider(url, **kwargs):
            if "tpex.org.tw" in url:
                raise ReadTimeout(RAW)
            response = Mock()
            if url.endswith("/T86"):
                response.json.return_value = {
                    "stat": "OK", "date": kwargs["params"]["date"],
                    "fields": ["證券代號", "證券名稱", "外陸資買進股數(不含外資自營商)",
                               "外陸資賣出股數(不含外資自營商)"],
                    "data": [["2603", "長榮", "200", "100"]],
                }
            else:
                response.json.return_value = [{"公司代號": "2603", "已發行普通股數": "10000"}]
            return response

        market_data.fetch_institutional_market_data.clear()
        self.addCleanup(market_data.fetch_institutional_market_data.clear)
        self.stack.enter_context(patch.object(market_data.requests, "get", side_effect=provider))
        self.stack.enter_context(patch.object(rankings_view, "load_latest_institutional_top10_snapshot_date", return_value=None))
        self.stack.enter_context(patch.object(rankings_view, "save_institutional_top10_snapshot",
                                              side_effect=AssertionError("loading must not write")))
        title = "📊 當日全市場三大法人佔股本比 Top 10"
        from zhengxu.module_registry import module_display_name

        app = nav(AppTest.from_string(SCRIPT).run(), module_display_name(title))
        app.button(key="load_inst_top10").click().run()
        self.assertFalse(app.exception)
        visible = "\n".join(x.value for group in (app.caption, app.info, app.warning, app.error, app.text)
                            for x in group)
        self.assertIn("櫃買中心（TPEx）法人資料：回應逾時", visible)
        self.assertIn("櫃買中心（TPEx）股本資料：回應逾時", visible)
        self.assertIn("2603", visible)
        self.assertNotIn("HTTPSConnectionPool", visible)
        self.assertNotIn("**市場心理重點", visible)
