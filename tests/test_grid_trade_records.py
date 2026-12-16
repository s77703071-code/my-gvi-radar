from datetime import date
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from zhengxu import application, grid_trade_records as records, grid_workspace
from zhengxu.foundation import ServiceReadError
from zhengxu.module_registry import GRID_PAGE_KEY, GRID_WORKSPACE, module_display_name

A = "00000000-0000-0000-0000-000000000011"
B = "00000000-0000-0000-0000-000000000022"


def test_grid_route_manual_save_unknown_response_retry_and_account_isolation(monkeypatch):
    monkeypatch.setenv("GVI_GRID_WORKSPACE", "1")
    active = {"id": 17, "supabase_user_id": A, "access_token": "synthetic"}
    monkeypatch.setattr(application, "init_db", lambda: None)
    monkeypatch.setattr(application, "render_account_gate", lambda: active)
    monkeypatch.setattr(application, "read_access", lambda *_: {})
    monkeypatch.setattr(application, "_render_investment_workbench", lambda *_: None)
    monkeypatch.setattr(grid_workspace, "render_analysis", lambda *_ , **__: None)
    saved, writes = {}, []

    def service(account, table, verb, *, params, payload, representation):
        assert table == records.TABLE
        owner = account["supabase_user_id"]
        if verb == "POST":
            assert owner == payload["user_id"] and representation
            writes.append(payload["record_id"])
            if payload["record_id"] in saved:
                return SimpleNamespace(status_code=409)
            saved[payload["record_id"]] = payload.copy()
            raise ServiceReadError()  # Simulated network drop after server commit.
        assert params["user_id"] == "eq."+owner
        rows = [row for row in saved.values() if row["user_id"] == owner]
        if "record_id" in params:
            rows = [row for row in rows if params["record_id"] == "eq."+row["record_id"]]
        return SimpleNamespace(status_code=200, json=lambda: rows)

    monkeypatch.setattr(records, "research_table_request", service)
    app = AppTest.from_string("from zhengxu.application import run\nrun()").run()
    next(w for w in app.button if w.label == module_display_name(GRID_WORKSPACE)).click().run()
    assert records.LABEL not in app.radio(key=GRID_PAGE_KEY).options
    monkeypatch.setenv(records.FEATURE, "1")
    app.run().radio(key=GRID_PAGE_KEY).set_value(records.LABEL).run()
    assert not app.exception and len(writes) == 0
    next(w for w in app.text_input if w.label == "股票代碼").set_value("2603.TW")
    next(w for w in app.text_input if w.label == "每股成交價").set_value("245.05")
    next(w for w in app.selectbox if w.label == "成交類型").set_value("manual")
    next(w for w in app.text_area if w.label.startswith("備註")).set_value("A 私人記錄")
    next(w for w in app.button if w.label == "儲存網格紀錄").click().run()
    assert not app.exception and len(saved) == 1 and any("尚未確認寫入" in w.value for w in app.warning)
    next(w for w in app.button if w.label == "檢查／重試同一筆").click().run()
    assert not app.exception and len(set(writes)) == len(saved) == 1
    assert any("網格紀錄已儲存" in w.value for w in app.success), (writes, [w.value for w in app.warning])
    table = next(w.value for w in app.dataframe if "成交日" in w.value)
    assert table.iloc[0]["備註"] == "A 私人記錄" and table.iloc[0]["成交價"] == "245.05"
    active.update(id=18,supabase_user_id=B)
    app.run()
    assert not app.exception and not any("成交日" in w.value for w in app.dataframe)
    assert records.LABEL in app.radio(key=GRID_PAGE_KEY).options
    active.pop("access_token")
    app.run()
    assert records.LABEL not in app.radio(key=GRID_PAGE_KEY).options


@pytest.mark.parametrize("index,bad", [(0,date(2999,1,1)),(1,"2603"),(4,"USD"),(5,"0"),(6,0),
                                       (7,"1.00123"),(8,"0.019"),(9,"字"*1001)])
def test_rejects_bad_input_without_rounding_or_truncation(index,bad):
    values=[date(2026,1,1),"2603.TW","simulation","buy","TWD",None,1,"1.0012","20","正常"]
    values[index]=bad
    with pytest.raises(ValueError):
        records.record_values(*values)


def test_logout_clears_retry_data():
    app = AppTest.from_string("""
import streamlit as st
from zhengxu.workbench import _logout_account
st.session_state["grid_trade_records:17:pending"] = ("id", {"note": "private"})
_logout_account()
st.text(str(sorted(st.session_state.keys())))
""").run()
    assert not app.exception and "grid_trade_records" not in app.text[0].value
