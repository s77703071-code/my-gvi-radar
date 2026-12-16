"""One real app session from guest to A to guest to B, using only fixture I/O."""
from types import SimpleNamespace

import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu import account_view, application, grid_workspace, guest_research, research_drafts
from zhengxu.module_registry import GRID_PAGE_KEY, GRID_WORKSPACE, module_display_name
from zhengxu.research_workflow_view import render_research_workflow
from zhengxu.satellite_grid_view import SATELLITE_GRID

A, B = "00000000-0000-0000-0000-000000000011", "00000000-0000-0000-0000-000000000022"
ROW = "00000000-0000-0000-0000-000000000013"
PRIVATE = "只給 A 的隔離驗收草稿"


def test_guest_login_private_modules_logout_and_second_account(monkeypatch):
    for flag in ("GVI_GUEST_RESEARCH", "GVI_GRID_WORKSPACE", "GVI_SATELLITE_GRID_RESEARCH", "GVI_RESEARCH_DRAFTS"):
        monkeypatch.setenv(flag, "1")
    for flag in ("GVI_AUTH_SESSION_REFRESH", "GVI_ACCOUNT_SESSION_GUARD", "GVI_DUAL_GRID_ACCESS",
                 "GVI_ACCOUNT_WATCHLIST", "GVI_ACCOUNT_PROFILE", "GVI_PLATFORM_MODULE_ACCESS"):
        monkeypatch.setenv(flag, "0")
    monkeypatch.setattr(account_view, "read_guest_modes", lambda: frozenset({"market"}))
    bars = pd.DataFrame({"Open": [98.], "High": [100.], "Low": [96.],
                         "Close": [97.], "Volume": [50]}, index=pd.DatetimeIndex(["2026-12-16"]))
    monkeypatch.setattr(guest_research, "read_prices", lambda _: bars)
    login_events, db_events, private_reads = [], [], []

    def auth(email, password):
        assert password == "synthetic only"
        login_events.append(email)
        name = email[0]
        uid, local = (A, 17) if name == "a" else (B, 27)
        return {"id": local, "username": "fixture-" + name, "supabase_user_id": uid}

    def private_read(account, table, method, *, params, payload, representation):
        owner = account["supabase_user_id"]
        assert table == research_drafts.TABLE and method == "GET" and not representation and payload is None
        assert params["user_id"] == f"eq.{owner}"
        private_reads.append(owner)
        rows = ([{"user_id": A, "draft_id": ROW, "title": PRIVATE,
                  "symbol": "1815.TWO", "note": "A 的私人假資料", "revision": 1}] if owner == A else [])
        return SimpleNamespace(status_code=200, json=lambda: rows)

    monkeypatch.setattr(account_view, "_verify_account", auth)
    monkeypatch.setattr(application, "init_db", lambda: db_events.append("init"))
    monkeypatch.setattr(application, "read_access", lambda *_: {})
    monkeypatch.setattr(application, "_render_investment_workbench",
                        lambda account, _: render_research_workflow(account, None))
    monkeypatch.setattr(grid_workspace, "render_analysis", lambda *_a, **_k: None)
    monkeypatch.setattr(research_drafts, "research_table_request", private_read)

    app = AppTest.from_string("from zhengxu.application import run\nrun()").run()
    app.button(key="guest_research_open_button").click().run()
    app.button(key="guest_research_run").click().run()
    assert not app.exception and app.get("plotly_chart")
    assert not db_events and not private_reads
    assert not any(SATELLITE_GRID in w.options or "私人草稿" in w.options for w in app.radio)

    def login(email):
        app.text_input(key="login_username_main").set_value(email)
        app.text_input(key="login_password_main").set_value("synthetic only")
        next(b for b in app.button if b.label == "登入").click().run()
        assert not app.exception

    def open_satellite():
        next(b for b in app.button if b.label == module_display_name(GRID_WORKSPACE)).click().run()
        app.radio(key=GRID_PAGE_KEY).set_value(SATELLITE_GRID).run()
        assert not app.exception
        return next(w for w in app.selectbox if w.label == "研究分類（僅本次登入）")

    app.button(key="guest_research_login").click().run()
    login("a@example.invalid")
    app.radio(key="workbench_research_area").set_value("私人草稿").run()
    assert any(PRIVATE in option for w in app.selectbox for option in w.options)
    assert private_reads and all(owner == A for owner in private_reads)
    open_satellite().set_value("衛星").run()
    assert "衛星" in app.session_state["satellite_grid:17:tier_marks"].values()

    app.button(key="account_logout").click().run()
    assert not app.exception
    assert "satellite_grid:17:tier_marks" not in app.session_state and "auth_user" not in app.session_state
    count = len(private_reads)
    app.button(key="open_public_demo").click().run()
    assert not any("私人草稿" in w.options for w in app.radio) and len(private_reads) == count
    app.button(key="close_public_demo").click().run()

    app.button(key="open_account_login").click().run()
    login("b@example.invalid")
    app.radio(key="workbench_research_area").set_value("私人草稿").run()
    assert not any(PRIVATE in option for w in app.selectbox for option in w.options)
    assert private_reads[count:] and all(owner == B for owner in private_reads[count:])
    assert open_satellite().value == "觀察"
    assert any("資料不足，僅試算" in w.value for w in app.info)
    assert login_events == ["a@example.invalid", "b@example.invalid"]
