"""Run signed-out short paths through the real app; no real data or account credentials."""
from unittest.mock import patch
import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from zhengxu import account_view, application, guest_research as guest

SCRIPT="from zhengxu.application import run\nrun()"


def _bars(symbol):
    idx=pd.bdate_range("2026-08-01",periods=80)
    price=np.linspace(80,100,len(idx))+np.sin(np.arange(len(idx))/4)*12
    if symbol=="2207.TW":
        return pd.DataFrame(columns=guest.COLUMNS)
    return pd.DataFrame({"Open":price-.1,"High":price+1,"Low":price-1,
                         "Close":price,"Volume":100},index=idx)


def test_signed_out_can_chart_screen_backtest_without_account_io(monkeypatch):
    monkeypatch.setenv("GVI_GUEST_RESEARCH","1")
    with patch.object(account_view,"read_guest_modes",return_value=frozenset({"market","screen","backtest"})), \
         patch.object(application,"init_db",side_effect=AssertionError("guest entered account DB")) as init, \
         patch.object(application,"read_access",side_effect=AssertionError("guest called account ACL")), \
         patch.object(account_view,"_verify_account",side_effect=AssertionError("guest login called")), \
         patch.object(guest,"read_prices",side_effect=_bars) as prices:
        app=AppTest.from_string(SCRIPT).run()
        assert not app.exception
        app.button(key="guest_research_open_button").click().run()
        assert not app.exception
        prices.assert_not_called()
        assert any("公開研究工具" in item.value for item in app.subheader)
        app.button(key="guest_research_run").click().run()
        assert not app.exception
        assert len(app.get("plotly_chart")) == 1
        assert any("未還原日線" in item.value for item in app.caption)
        assert prices.call_count == 1
        app.run()
        assert prices.call_count == 1
        app.radio(key="guest_research_action").set_value("基本選股").run()
        assert not app.get("plotly_chart")
        app.button(key="guest_research_run").click().run()
        assert not app.exception
        assert any("母體 4 檔" in item.value for item in app.caption)
        assert any("2207.TW" in item.value for item in app.warning)
        assert prices.call_count == 5
        app.radio(key="guest_research_action").set_value("限量策略回測").run()
        app.button(key="guest_research_run").click().run()
        assert not app.exception
        assert any("已平倉筆數" in table.value.columns for table in app.dataframe)
        assert any("下一根開盤" in item.value for item in app.caption)
        assert prices.call_count == 6
        assert not any("帳本" in item.label or "管理" in item.label for item in app.button)
        init.assert_not_called()


def test_flag_off_and_login_remain_separate(monkeypatch):
    monkeypatch.setenv("GVI_GUEST_RESEARCH","0")
    with patch.object(application,"init_db") as init, patch.object(guest,"read_prices") as prices:
        app=AppTest.from_string(SCRIPT).run()
        assert not app.exception and not any(b.key=="guest_research_open_button" for b in app.button)
        init.assert_not_called()
        app.button(key="open_account_login").click().run()
        assert not app.exception
        assert any(x.label=="註冊 Email" for x in app.text_input)
        init.assert_called_once()
        prices.assert_not_called()


def test_invalid_symbol_and_unfinished_or_invalid_bars_never_present():
    with patch.object(guest,"read_twse_public") as fetch:
        with pytest.raises(ValueError):
            guest.read_prices("unapproved")
        fetch.assert_not_called()
    frame=_bars("2330.TW").tail(3)
    frame.iloc[0,frame.columns.get_loc("High")]=1
    bars=guest._verified_bars(frame,frame.index[-1])
    assert list(bars.index)==[frame.index[1]]


def test_admin_removal_blocks_guest_on_existing_session(monkeypatch):
    monkeypatch.setenv("GVI_GUEST_RESEARCH","1")
    modes={"market","backtest"}
    with patch.object(account_view,"read_guest_modes",side_effect=lambda:frozenset(modes)), \
         patch.object(guest,"read_prices",side_effect=_bars) as prices:
        app=AppTest.from_string(SCRIPT).run()
        app.button(key="guest_research_open_button").click().run()
        assert app.radio(key="guest_research_action").options == ["公開行情／K 線","限量策略回測"]
        app.button(key="guest_research_run").click().run()
        assert len(app.get("plotly_chart"))==1
        modes.remove("market")
        app.run()
        assert not app.exception and not app.get("plotly_chart")
        assert app.radio(key="guest_research_action").options == ["限量策略回測"]
        modes.clear()
        app.run()
        assert not any(x.key=="guest_research_run" for x in app.button)
        assert prices.call_count == 1


def test_public_manifest_does_not_accept_server_unknown_modules_or_member_data():
    from zhengxu import guest_access
    payload={"market":True,"screen":1,"backtest":"true","trade_journal":True}
    with patch.object(guest_access,"_supabase_auth_config",return_value=("https://test.supabase.co","sb_publishable_fixture")), \
         patch.object(guest_access,"_dual_grid_public_api_key",return_value=True), \
         patch.object(guest_access.requests,"get") as get:
        get.return_value.status_code=200
        get.return_value.json.return_value=payload
        assert guest_access.read_guest_modes()==frozenset({"market"})
        assert get.call_args.kwargs["headers"]=={"apikey":"sb_publishable_fixture"}
        get.return_value.status_code=503
        assert guest_access.read_guest_modes()==frozenset()


def test_twse_licensed_dataset_parses_one_dated_file_and_rejects_mixed_days():
    from zhengxu.guest_prices import parse_open_data
    raw=("日期,證券代號,開盤價,最高價,最低價,收盤價,成交股數\n"
         '1151215,2330,"1,100",1110,1090,1110,"10,000"\n').encode()
    day, rows=parse_open_data(raw, ("2330",))
    assert day.isoformat()=="2026-12-15" and rows.loc["2330","Open"]==1100
    with pytest.raises(ValueError):
        parse_open_data(raw+b"1151216,2603,200,210,199,210,1000\n",("2330","2603"))
