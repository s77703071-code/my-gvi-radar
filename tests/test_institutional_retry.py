from datetime import datetime
from unittest.mock import Mock, patch

from requests.exceptions import ReadTimeout
from streamlit.testing.v1 import AppTest
from zhengxu import application, market_data, rankings_view
from zhengxu.institutional_market_cache import InstitutionalMarketCache, PARTIAL_TTL
from zhengxu.module_registry import module_display_name


def test_cache_negative_expiry_retry_limit_and_complete_ttl():
    clock = [1.]
    now = lambda: clock[0]
    cache = InstitutionalMarketCache()
    bad = ({"2603":{"市場":"上市"}}, {"2603":1000}, ["outage"])
    good = ({"2603":{"市場":"上市"},"3293":{"市場":"上櫃"}}, {"2603":1000,"3293":1000}, [])
    load=Mock(side_effect=[bad,bad,bad,good])
    assert cache.fetch(load,clock=now)==bad
    touched=cache.fetch(load,clock=now)
    touched[0]["2603"]["市場"]="caller changed own copy"
    assert cache.fetch(load,clock=now)==bad
    assert load.call_count==1
    assert cache.fetch(load,retry=True,clock=now)==bad  # first manual retry is immediate
    clock[0]+=14
    assert cache.fetch(load,retry=True,clock=now)==bad
    assert load.call_count==2
    clock[0]+=PARTIAL_TTL
    assert cache.fetch(load,clock=now)==bad
    assert load.call_count==3
    assert cache.fetch(load,retry=True,clock=now)==good
    for add in (0,30,2400):
        clock[0]+=add
        assert cache.fetch(load,retry=True,clock=now)==good
    assert load.call_count==4


def test_recovered_tpex_returns_both_markets_on_second_click_without_writes():
    health={"tpex":False,"day":None}
    source_calls=[]
    danger="HTTPSConnectionPool('tpex.org.tw') internal message"
    def exchange(url,**kwargs):
        source_calls.append(url)
        reply=Mock()
        if ".tpex.org.tw/" in url and not health["tpex"]:
            raise ReadTimeout(danger)
        if url.endswith("/T86"):
            day=kwargs["params"]["date"]
            health["day"]=day
            reply.json.return_value={
                "date":day,"stat":"OK",
                "fields":["證券代號","證券名稱","外陸資買進股數(不含外資自營商)","外陸資賣出股數(不含外資自營商)",
                          "投信買進股數","投信賣出股數","自營商買進股數(自行買賣)","自營商賣出股數(自行買賣)",
                          "自營商買進股數(避險)","自營商賣出股數(避險)"],
                "data":[["2603","長榮","200","100","50","10","40","30","40","30"]],
            }
        elif url.endswith("/tpex_3insti_daily_trading"):
            y,m,d=datetime.strptime(health["day"],"%Y%m%d").timetuple()[:3]
            reply.json.return_value=[{"SecuritiesCompanyCode":"3293","CompanyName":"鈊象",
                "Date":f"{y-1911:03d}{m:02d}{d:02d}",
                "Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Total Buy":"200",
                "Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Total Sell":"100",
                "SecuritiesInvestmentTrustCompanies-TotalBuy":"50","SecuritiesInvestmentTrustCompanies-TotalSell":"10",
                "Dealers-TotalBuy":"80","Dealers-TotalSell":"60"}]
        else:
            reply.json.return_value=[{"公司代號":"3293" if "tpex.org.tw" in url else "2603",
                                       "已發行普通股數":"10000"}]
        return reply

    market_data.fetch_institutional_market_data.clear()
    with (patch.object(application,"init_db"),patch.object(application,"render_account_gate",return_value={"id":17}),
          patch.object(application,"read_access",return_value={}),patch.object(application,"_render_investment_workbench"),
          patch.object(market_data.requests,"get",side_effect=exchange),
          patch.object(rankings_view,"load_latest_institutional_top10_snapshot_date",return_value=None),
          patch.object(rankings_view,"save_institutional_top10_snapshot",side_effect=AssertionError("load is read-only")) as save):
        try:
            app=AppTest.from_string("from zhengxu.application import run\nrun()").run()
            title=module_display_name("📊 當日全市場三大法人佔股本比 Top 10")
            next(b for b in app.button if b.label==title and b.key.startswith("workbench_menu_")).click().run()
            app.button(key="load_inst_top10").click().run()
            assert not app.exception
            assert len(source_calls)==4
            assert "重試" in app.button(key="load_inst_top10").label
            shown="\n".join(v.value for c in (app.caption,app.info,app.warning,app.text) for v in c)
            assert "櫃買中心（TPEx）法人資料：回應逾時" in shown
            assert "櫃買中心（TPEx）股本資料：回應逾時" in shown
            assert "股票代碼：2603" in shown and danger not in shown
            assert not any(b.key=="record_inst_top10" for b in app.button)
            health["tpex"]=True
            app.button(key="load_inst_top10").click().run()
            assert not app.exception and len(source_calls)==8
            assert "重試" not in app.button(key="load_inst_top10").label
            assert any(b.key=="record_inst_top10" for b in app.button)
            assert not any("回應逾時" in x.value for x in app.caption)
            app.button(key="load_inst_top10").click().run()
            assert len(source_calls)==8
            save.assert_not_called()
        finally:
            market_data.fetch_institutional_market_data.clear()
