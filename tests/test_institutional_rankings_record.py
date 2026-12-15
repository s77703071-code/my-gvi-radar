from pathlib import Path
from sqlite3 import connect
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from zhengxu import application, market_data, panel, rankings_view, storage
from zhengxu.module_registry import analysis_feature_statuses


TITLE = "📊 當日全市場三大法人佔股本比 Top 10"


def input_fixture(other_day="1151215"):
    trades, shares = {}, {}
    for code, market, day in (("2603", "上市", "20261215"), ("3293", "上櫃", other_day)):
        trades[code] = {"市場": market, "日期": day, "股票名稱": code}
        for investor in ("外資", "投信", "自營商"):
            trades[code].update({investor + "買進股數": 200, investor + "賣出股數": 100,
                                 investor + "買賣超股數": 100})
        shares[code] = 10_000
    return trades, shares, []


class InstitutionalRankingsRecord(TestCase):
    def test_actual_panel_reruns_read_only_until_record_and_disallow_same_day_rewrite(self):
        script = '''
import streamlit as st
from zhengxu.panel import render_analysis
owner = st.radio("Fixture account", [1, 2])
render_analysis({"id": owner}, "2603.TW", "📊 當日全市場三大法人佔股本比 Top 10", "一般白話", show_title=False)
'''
        with TemporaryDirectory() as folder, patch.object(
            rankings_view, "fetch_institutional_market_data", return_value=input_fixture()
        ) as fetch, patch.object(
            panel, "render_stock_diagnosis", side_effect=AssertionError("Must not run hidden market cache writer")
        ), patch.object(rankings_view, "save_institutional_top10_snapshot",
                        wraps=market_data.save_institutional_top10_snapshot) as save:
            db = Path(folder) / "empty.sqlite"
            with patch.object(storage, "DB_FILE", str(db)), patch.object(market_data, "DB_FILE", str(db)):
                storage.init_db()
                def snapshot_count():
                    with connect(db) as conn:
                        return conn.execute("SELECT COUNT(DISTINCT snapshot_date) FROM institutional_top10_appearances").fetchone()[0]
                original_bytes = db.read_bytes()
                app = AppTest.from_string(script, default_timeout=15).run()
                assert not app.exception
                app.button(key="load_inst_top10").click().run()
                assert not app.exception
                assert snapshot_count() == 0 and db.read_bytes() == original_bytes
                save.assert_not_called()
                app.run()
                assert fetch.call_count == 1
                self.assertEqual(app.button(key="record_inst_top10").label, "記錄觀察（2026-12-15）")
                app.button(key="record_inst_top10").click().run()
                assert not app.exception
                save.assert_called_once()
                self.assertTrue(any("2026-12-15 已有觀察紀錄" in item.value for item in app.success))
                assert snapshot_count() == 1
                saved_bytes = db.read_bytes()
                app.run()
                assert app.button(key="record_inst_top10").disabled
                save.assert_called_once()
                app.radio[0].set_value(2).run()
                assert not app.exception
                assert not any(widget.key == "record_inst_top10" for widget in app.button)
                save.assert_called_once()
                app.button(key="load_inst_top10").click().run()
                app.button(key="record_inst_top10").click().run()
                assert not app.exception
                assert snapshot_count() == 1 and db.read_bytes() == saved_bytes

    def test_different_dates_cannot_be_recorded_and_read_never_creates_database(self):
        trades, shares, _ = input_fixture("1151214")
        frame = market_data.build_institutional_rankings(trades, shares)
        with TemporaryDirectory() as folder:
            db = Path(folder) / "not-created.sqlite"
            with patch.object(market_data, "DB_FILE", str(db)):
                self.assertEqual(market_data.save_institutional_top10_snapshot(frame), (None, 0))
                self.assertIsNone(market_data.load_latest_institutional_top10_snapshot_date())
                self.assertTrue(market_data.load_institutional_top10_consecutive_appearances("外資", "2026-12-15").empty)
                self.assertFalse(db.exists())

    def test_gvi_label_tracks_flag_while_other_features_are_honest_about_placement(self):
        self.assertEqual(analysis_feature_statuses(False)[0][1], "此環境未開放")
        self.assertIn("三核心策略雷達", analysis_feature_statuses(True)[0][2])
        self.assertIn("非獨立模組", analysis_feature_statuses(True)[1][1])
        self.assertEqual(analysis_feature_statuses(True)[2][1], "未開放獨立模組")

    def test_real_sidebar_status_does_not_create_or_grant_routes(self):
        flags = set()
        with patch.object(application, "init_db"), patch.object(
            application, "render_account_gate", return_value={"id": 17}
        ), patch.object(application, "read_access", return_value={}), patch.object(
            application, "_render_platform_view"
        ), patch.object(application, "feature_enabled", side_effect=flags.__contains__):
            app = AppTest.from_string("from zhengxu.application import run\nrun()", default_timeout=15).run()
            self.assertFalse(app.exception)
            self.assertIn("**GVI 因子驗證｜此環境未開放**", [item.value for item in app.markdown])
            self.assertIn("**熱力圖｜回測內提供，非獨立模組**", [item.value for item in app.markdown])
            visible = app.selectbox(key="sidebar_strategy_selector").options
            self.assertFalse(any("GVI 因子驗證" in option or "進出場時機" in option for option in visible))
            self.assertFalse(any("背景工作" in option or "模組權限管理" in option for option in visible))
            flags.add("GVI_RADAR_FACTOR_STUDY")
            app.run()
            self.assertIn("**GVI 因子驗證｜可使用**", [item.value for item in app.markdown])
            self.assertEqual(app.selectbox(key="sidebar_strategy_selector").options, visible)
