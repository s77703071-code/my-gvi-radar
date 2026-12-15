from unittest import TestCase
from unittest.mock import Mock, patch

from requests.exceptions import ReadTimeout
from streamlit.testing.v1 import AppTest

from zhengxu import market_data, rankings_view
from zhengxu.institutional_source_status import institutional_source_notice


RAW_ERROR = "HTTPSConnectionPool(host='openapi.twse.com.tw') timeout: /v1/private?token=never-show"


class InstitutionalDisplayStatusTest(TestCase):
    def test_real_fetch_timeout_and_older_error_cannot_leak_to_view(self):
        def recover_unless_twse_shares(url, **kwargs):
            if url.startswith("https://openapi.twse.com.tw/"):
                raise ReadTimeout(RAW_ERROR)
            reply = Mock()
            reply.json.return_value = {"stat": "no data"} if url.endswith("/T86") else []
            return reply

        market_data.fetch_institutional_market_data.clear()
        self.addCleanup(market_data.fetch_institutional_market_data.clear)
        with patch.object(market_data.requests, "get", side_effect=recover_unless_twse_shares):
            _, _, errors = market_data.fetch_institutional_market_data()
        notice = institutional_source_notice([*errors, RAW_ERROR])
        self.assertIn("證交所（TWSE）股本資料：回應逾時", notice)
        self.assertIn("最近 8 日無可用報表", notice)
        self.assertIn("官方來源有未能確認的讀取問題", notice)
        self.assertNotIn("OpenAPI", notice)
        self.assertNotIn("token=", notice)

        script = ("from zhengxu.rankings_view import render_rankings\n"
                  'render_rankings(lambda *a: None, {"id":1})')
        with patch.object(rankings_view, "fetch_institutional_market_data", return_value=({}, {}, [*errors, RAW_ERROR])):
            app = AppTest.from_string(script).run()
            app.button(key="load_inst_top10").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any("股本資料：回應逾時" in item.value for item in app.caption))
            self.assertFalse(any("token=" in item.value for item in app.caption))
            copy = next(item.value for item in app.info if "市場心理重點" in item.value)
            self.assertNotIn("**", copy)
