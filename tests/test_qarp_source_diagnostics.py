from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from curl_cffi.requests.exceptions import Timeout
from yfinance.exceptions import YFRateLimitError
from streamlit.testing.v1 import AppTest

from zhengxu import application, panel, radar_view
from zhengxu.module_registry import RADAR_DISPLAY_NAME
from zhengxu.qarp import read_qarp_inputs

A,B,C="2330.TW","3293.TWO","2603.TW"
RAW="internal provider message: must not render"


class Delayed:
    info={"trailingPE":15}
    @property
    def quarterly_cashflow(self):
        raise Timeout(RAW)
    @property
    def cashflow(self):
        raise YFRateLimitError()
    @property
    def income_stmt(self):
        raise Timeout(RAW)


def test_qap_provider_exceptions_not_reported_as_empty_financial_statements():
    import requests
    seen=[]
    q=read_qarp_inputs(Delayed(),Delayed.info,report_source_issue=lambda a,b:seen.append((a,b)))
    assert q.cash_flow.value is q.peg.value is None
    assert seen==[("Yahoo Finance 近四季現金流量表","逾時"),
                  ("Yahoo Finance 年度現金流量表","來源限制"),
                  ("Yahoo Finance 年度損益表（EPS）","逾時")]
    assert RAW not in q.screening_detail()
    assert all(word in q.screening_detail() for word in ("來源限制","年度損益表","逾時"))

    class WithFallback(Delayed):
        cashflow=pd.DataFrame([[50.]],index=["Free Cash Flow"],columns=[pd.Timestamp("2025-12-31")])
        @property
        def fast_info(self):
            raise requests.exceptions.ReadTimeout(RAW)
    q=read_qarp_inputs(WithFallback(),{"pegRatio":1.2},now="2026-12-16")
    assert q.cash_flow.value==50
    assert q.peg.value==1.2
    assert q.cash_flow_yield.value is None and "快速市值欄位：逾時" in q.screening_detail()
    assert RAW not in q.screening_detail()


def test_real_radar_entry_splits_confirmed_source_errors_from_missing_fields():
    bars=pd.DataFrame({"Close":[100.], "Volume":[50]},index=pd.DatetimeIndex(["2026-12-15"]))
    companies={A:Delayed(),B:SimpleNamespace(info={},quarterly_cashflow=pd.DataFrame(),cashflow=pd.DataFrame()),
               C:SimpleNamespace(info={"freeCashflow":30,"marketCap":1000,"pegRatio":1.2})}
    fetched=[]
    def get_company(symbol):
        fetched.append(symbol)
        return companies[symbol]
    def write_cache(symbol, *, stock=None, info=None, report_source_issue=None):
        assert stock is companies[symbol] and info is companies[symbol].info
        return {}
    with ExitStack() as stack:
        def override(module,key,value):
            return stack.enter_context(patch.object(module,key,value))
        for key,value in {
            "init_db":lambda:None,"render_account_gate":lambda:{"id":17},"read_access":lambda *_:{},
            "_render_investment_workbench":lambda *_:None,
        }.items():
            override(application,key,value)
        override(panel,"_render_market_overview",lambda *_:None)
        override(radar_view,"AUTO_TW_UNIVERSE",(A,B,C))
        override(radar_view,"DB_FILE",":memory:")
        override(radar_view,"signature_save_to_db",write_cache)
        override(radar_view,"calculate_chip_and_backtest",lambda *_:(None,"資料不足",None))
        override(radar_view.yf,"Ticker",get_company)
        override(radar_view.yf,"download",lambda *a,**k:bars)
        app=AppTest.from_string("from zhengxu.application import run\nrun()").run()
        next(w for w in app.button if w.label==RADAR_DISPLAY_NAME and w.key.startswith("workbench_menu_")).click().run()
        app.checkbox(key="strat_gvi_check").uncheck()
        app.checkbox(key="strat_qarp_check").check()
        next(w for w in app.button if "掃描台股核心名單" in w.label).click().run()
        assert not app.exception and fetched == [A,B,C]
        assert any("資料不足中：1 檔同時有來源異常，1 檔未觀察到明確來源異常" in c.value for c in app.caption)
        assert any("QARP 可用資料：1／3" in c.value for c in app.caption)
        audit=next(w.value for w in app.dataframe if "來源警示" in w.value.columns).set_index("代碼")
        assert "現金流量表" in audit.loc[A,"來源警示"] and "來源限制" in audit.loc[A,"來源警示"]
        assert audit.loc[B,"來源警示"]=="" and "近四季自由現金流" in audit.loc[B,"原因"]
        assert audit.loc[C,"狀態"]=="通過"
        assert RAW not in audit.to_string()
