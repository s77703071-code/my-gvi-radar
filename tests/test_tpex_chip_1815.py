from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch
from streamlit.testing.v1 import AppTest
import pandas as pd

ROW = {"日期":"2026-12-15", "市場":"上櫃", "外資買賣超股數":-2364812,"投信買賣超股數":0,"自營商買賣超股數":-84568}

def app():
    import pandas as pd
    from zhengxu.chip_view import render_chip_flow
    render_chip_flow({"id":1},pd.DataFrame(),"1815.TWO","1日")

class ChipViewTests(TestCase):
    def render(self, data, history):
        with ExitStack() as stack:
            for name,val in (("fetch_institutional_market_data",data),("load_chip_flow_observations",history),
                             ("render_taifex_positions",None),("_render_tdcc_concentration",None),("get_finmind_api_token",None)):
                stack.enter_context(patch(f"zhengxu.chip_view.{name}",return_value=val))
            saved = stack.enter_context(patch("zhengxu.chip_view.save_chip_flow_observation"))
            result = AppTest.from_function(app).run()
            saved.assert_not_called()
        self.assertFalse(result.exception)
        return result

    def test_real_report_fields_display_without_shares_and_no_write(self):
        result = self.render(({"1815":ROW},{},[]),pd.DataFrame())
        self.assertTrue(any(m.value=="法人當日偏賣" for m in result.metric))
        self.assertTrue(any("發行股數暫缺" in x.value for x in result.caption))
        self.assertEqual(result.dataframe[0].value["當日買賣超（股）"].tolist(),[-2364812,0,-84568])

    def test_outage_keeps_old_date_separate(self):
        from zhengxu.institutional_source_status import InstitutionalSource,InstitutionalFailure,InstitutionalIssue
        issue = InstitutionalIssue(InstitutionalSource.TPEX_TRADES,InstitutionalFailure.UNAVAILABLE)
        old = pd.DataFrame([{"trade_date":"2026-12-11","market":"上櫃","foreign_net":1,
                             "trust_net":0,"dealer_net":1,"issued_shares":None,"volume_shares":None}])
        result = self.render(({}, {},[issue]),old)
        self.assertTrue(any("櫃買中心" in x.value for x in result.warning))
        self.assertTrue(any("最後一筆" in x.value and "2026-12-11" in x.value for x in result.caption))
        self.assertFalse(any("當日買賣超（股）" in table.value for table in result.dataframe))
