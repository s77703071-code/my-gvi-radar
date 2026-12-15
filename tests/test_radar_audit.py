from datetime import date
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd
import requests
from streamlit.testing.v1 import AppTest

from zhengxu.market_data import calculate_chip_and_backtest, fetch_tw_official_pb_pe, read_market_snapshot
from zhengxu.radars import filter_radar_matches, radar_scan_audit, rank_radar_matches


class RadarAuditTests(TestCase):
    def test_level_and_trend_are_not_the_same_unit(self):
        def compute(close):
            frame = pd.DataFrame({"Close": close, "Low": close, "Volume": 100},
                                 index=pd.date_range("2026-12-01", periods=len(close)))
            return calculate_chip_and_backtest("TEST", frame, "1日")

        _, label, value = compute([100, 102, 104, 104, 104])
        self.assertGreater(value, 0)
        self.assertIn("分數連續 2 根下降", label)
        self.assertNotIn("%", label)
        _, label, value = compute([100, 110, 121, 134, 148])
        self.assertEqual(value, 6.0)
        self.assertIn("較前一根持平", label)
        self.assertIn("已達顯示上限", label)
        self.assertNotIn("0 根下降", label)
        _, label, value = compute([100, 100, 100, 100, 100])
        self.assertEqual(value, 0.0)
        self.assertIn("較前一根持平", label)
        _, label, value = compute([100, 100])
        self.assertIsNone(value)
        self.assertIn("資料不足", label)

    def test_qualified_count_before_top20_and_percentile_calculation(self):
        valid = [{"股票代碼":f"T{i:02}", "gvi_raw":.3, "mo_raw":82, "fcf_raw":2.5 + i,
                  "本益成長比(PEG)":1.0} for i in range(24)]
        rows = pd.DataFrame(valid + [
            {"股票代碼":"LOW", "gvi_raw":.1, "fcf_raw":2.5, "本益成長比(PEG)":1.5},
            {"股票代碼":"MISSING", "gvi_raw":.3, "fcf_raw":4, "QARP 資料說明":"歷史 EPS 不齊"},
        ])
        selected = (True, False, True)
        ranked = rank_radar_matches(filter_radar_matches(rows, *selected), *selected)
        universe = [*rows["股票代碼"], "TIMEOUT", "T00"]
        audit = radar_scan_audit(rows, universe, ranked, selected,
                                 skipped={"TIMEOUT":"個股掃描逾時"},
                                 issues={
                                     "TIMEOUT":[("Yahoo Finance", "逾時")],
                                     "T23":[("TPEx", "逾時"), ("TPEx", "逾時")],
                                 })
        self.assertEqual(audit["total"], 27)
        self.assertEqual(audit["counts"], {"通過":24,"未達門檻":1,"資料不足":1,"未完成掃描":1})
        self.assertIn("歷史 EPS 不齊", audit["records"]["MISSING"]["reason"])
        self.assertEqual(audit["records"]["T23"]["warnings"], ["TPEx：逾時"])
        self.assertEqual(audit["records"]["T23"]["total_score"], 76.0)
        self.assertEqual([r["子分數（滿分 100）"] for r in audit["records"]["T23"]["details"]],
                         ["52.08", "100.00", "只作門檻"])

    def test_tpex_ticker_keeps_correct_code_and_preserves_timeout(self):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"stat":"ok", "date":"20261215", "tables":[{
            "fields":["股票代號","公司名稱","本益比","每股股利","股利年度","殖利率(%)","股價淨值比","財報年/季"],
            "data":[["3293","Example","21","3","115","4.2","5.6","115/3"]],
            "totalCount":1,
        }]}
        notify = Mock()
        with patch("zhengxu.market_data.requests.get", return_value=response):
            self.assertEqual(fetch_tw_official_pb_pe("3293.TWO", day=date(2026, 12, 15), report_source_issue=notify), (5.6, 21.0))
        notify.assert_not_called()
        with patch("zhengxu.market_data.requests.get", side_effect=requests.exceptions.Timeout):
            self.assertEqual(fetch_tw_official_pb_pe("3293.TWO", day=date(2026, 12, 15), report_source_issue=notify), (None, None))
        notify.assert_called_once_with("TPEx 本益比／股價淨值比","逾時")

    def test_twse_schema_and_info_outage_fall_back_to_same_date_book_value(self):
        response = Mock(status_code=200)
        response.json.return_value = {"stat":"OK", "date":"20261215",
            "fields":["證券代號","證券名稱","收盤價","殖利率(%)","股利年度","本益比","股價淨值比","財報年/季"],
            "data":[["2603","Example","210","4","115","12","3","115/3"]], "total":1,
        }
        stock = Mock()
        type(stock).info = property(lambda _: (_ for _ in ()).throw(TimeoutError()))
        stock.history.return_value = pd.DataFrame({"Close":[205.]}, index=pd.DatetimeIndex(["2026-12-15"]))
        notify = Mock()
        with patch("zhengxu.market_data.requests.get", return_value=response) as get:
            row = read_market_snapshot("2603.TW", stock=stock, report_source_issue=notify)
        self.assertEqual(get.call_args.kwargs["params"]["date"], "20261215")
        self.assertEqual(row["book_value"], 70.)
        self.assertEqual(row["roe"], .25)
        notify.assert_called_once_with("Yahoo Finance 公司資料", "逾時")

    def test_tpex_missing_dated_close_never_uses_undated_spot(self):
        stock = Mock()
        stock.history.return_value = pd.DataFrame()
        with patch("zhengxu.market_data.fetch_tw_official_pb_pe", return_value=(3., 12., None)):
            row = read_market_snapshot("3293.TWO", stock=stock, info={"currentPrice":300., "bookValue":float("nan")})
        self.assertIsNone(row["book_value"])
        self.assertIsNone(row["gvi"])
        self.assertEqual(row["roe"], .25)

    def test_streamlit_audit_shows_failures_and_expandable_subscores(self):
        script = """
import pandas as pd
from zhengxu.radar_view import _render_scan_audit
from zhengxu.radars import filter_radar_matches, rank_radar_matches, radar_scan_audit
chosen = (True, False, False)
rows = pd.DataFrame([
  {"股票代碼":"PASS", "gvi_raw":.4, "mo_raw":None, "fcf_raw":None},
  {"股票代碼":"FAIL", "gvi_raw":.1, "mo_raw":None, "fcf_raw":None},
])
ranked = rank_radar_matches(filter_radar_matches(rows, *chosen), *chosen)
audit = radar_scan_audit(rows, ["PASS","FAIL","TIMEOUT","PASS"], ranked, chosen,
                         skipped={"TIMEOUT":"個股掃描逾時"},
                         issues={"TIMEOUT":[("TPEx", "逾時")]})
_render_scan_audit(audit)
"""
        app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        self.assertTrue(any("掃描母體（去重） 3 檔" in item.value and "逾時跳過 1 檔" in item.value
                            for item in app.caption))
        self.assertTrue(any("TIMEOUT" in item.value for item in app.caption))
        self.assertTrue(any("PEG 只用於門檻" in item.value for item in app.caption))
        app.selectbox(key="radar_scan_audit_symbol").set_value("FAIL").run()
        self.assertFalse(app.exception)
        subt = next(widget.value for widget in app.dataframe if "子分數（滿分 100）" in widget.value.columns)
        self.assertEqual(subt.iloc[0]["判定"], "未達門檻")
        self.assertEqual(subt.iloc[0]["子分數（滿分 100）"], "未排名")

    def test_legacy_positional_ratio_cache_cannot_qualify_gvi(self):
        from zhengxu.radar_scan import evaluate_radar_scan

        bars = pd.DataFrame({"Close":[100.], "Volume":[500]},
                            index=pd.DatetimeIndex(["2026-12-15"]))
        row = {"book_value": 95., "roe": .30, "bv_source":"TWSE/TPEx PB估算值",
               "roe_source":"TWSE/TPEx PB/PE代理值"}
        company = Mock()
        first = evaluate_radar_scan("2603.TW", "1日", bars, row, company, (True, False, False), info={})
        self.assertIsNone(first.evidence.values[0])
        self.assertIn("舊版估值欄位需重新查核", first.sources["gvi"])
        second = evaluate_radar_scan("2603.TW", "1日", bars, row, company, (True, False, False),
                                     info={"bookValue": 95., "returnOnEquity": .30})
        self.assertIsNotNone(second.evidence.values[0])
