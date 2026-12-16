from datetime import date
from unittest import TestCase
from unittest.mock import Mock, patch
from zhengxu.tpex_market_sessions import MARKET_FIELDS, read_tpex_month

JULY = date(2026,7,1)

class JulyReports(TestCase):
    def test_network_error_is_not_a_missing_trading_day(self):
        with patch("zhengxu.tpex_market_sessions.requests.get",return_value=Mock(status_code=530)):
            with self.assertRaisesRegex(ValueError, "2026-07.*市場.*HTTP 530"):
                read_tpex_month(JULY)

    def test_complete_reports_keep_dates_without_inserting_july_10(self):
        rows = [[f"2026/07/{d:02}","480","490","470","480","0"] for d in (9,13)]
        report = {"stat":"ok","date":"20260701","tables":[{"title":"櫃買指數(月查詢)",
                  "date":"115/07","fields":MARKET_FIELDS,"data":rows,"totalCount":2}]}
        with patch("zhengxu.tpex_market_sessions.requests.get",return_value=Mock(status_code=200,json=Mock(return_value=report))):
            self.assertEqual(read_tpex_month(JULY).days,(date(2026,7,9),date(2026,7,13)))
            report["tables"][0]["date"] = "115/06"
            with self.assertRaisesRegex(ValueError,"2026-07.*欄位或月份"):
                read_tpex_month(JULY)
