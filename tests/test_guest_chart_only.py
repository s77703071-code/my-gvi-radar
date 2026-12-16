from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu import account_view, application, guest_chart, guest_chart_access

SCRIPT = "from zhengxu.application import run\nrun()"


def test_market_only_renders_and_remote_close_purges_open_session(monkeypatch):
    monkeypatch.setenv("GVI_GUEST_CHART_ONLY", "1")
    flags = {"market", "screen", "backtest", "portfolio"}
    bars = pd.DataFrame({"Open":[100], "High":[101], "Low":[99], "Close":[100], "Volume":[1]},
                        index=pd.DatetimeIndex(["2026-12-15"]))
    with patch.object(account_view,"read_guest_modes",side_effect=lambda:frozenset(flags)), \
         patch.object(application,"init_db",side_effect=AssertionError("guest wrote account DB")) as init, \
         patch.object(application,"read_access",side_effect=AssertionError("guest read account permissions")), \
         patch.object(guest_chart,"read_prices",return_value=bars) as prices:
        app = AppTest.from_string(SCRIPT).run()
        app.button(key="guest_chart_open_button").click().run()
        assert not app.exception
        assert not any("選股" in w.label or "回測" in w.label or "帳本" in w.label for w in app.button)
        prices.assert_not_called()
        app.button(key="guest_chart_run").click().run()
        assert len(app.get("plotly_chart")) == 1
        assert any("2026-12-15" in w.value for w in app.caption)
        assert prices.call_count == 1
        flags.remove("market")
        app.run()
        assert not app.exception and not app.get("plotly_chart")
        assert "guest_chart_result" not in app.session_state
        assert not any(w.key == "guest_chart_open_button" for w in app.button)
        # A previous selection or forged UI state does not re-enable the tool.
        app.session_state["guest_chart_open"] = True
        app.query_params["module"] = "portfolio"
        app.run()
        assert not app.get("plotly_chart") and prices.call_count == 1
        init.assert_not_called()


def test_feature_off_preserves_login_view(monkeypatch):
    monkeypatch.delenv("GVI_GUEST_CHART_ONLY",raising=False)
    with patch.object(account_view,"read_guest_modes") as modes, patch.object(application,"init_db"):
        app = AppTest.from_string(SCRIPT).run()
        assert not app.exception and not any(w.key == "guest_chart_open_button" for w in app.button)
        app.button(key="open_account_login").click().run()
        assert not app.exception and any(w.label == "註冊 Email" for w in app.text_input)
        modes.assert_not_called()


def test_manifest_ignores_out_of_scope_or_non_boolean_flags(monkeypatch):
    monkeypatch.setattr(guest_chart_access,"_supabase_auth_config",lambda:("https://example.supabase.co","fake"))
    monkeypatch.setattr(guest_chart_access,"_dual_grid_public_api_key",lambda *args:True)
    with patch.object(guest_chart_access.requests,"get") as fetch:
        fetch.return_value = SimpleNamespace(status_code=200, json=lambda:{"market":1,"screen":True,"backtest":True})
        assert not guest_chart_access.read_guest_modes()
        fetch.return_value = SimpleNamespace(status_code=200, json=lambda:{"market":True,"screen":True,"backtest":True})
        assert guest_chart_access.read_guest_modes() == {"market"}
        assert fetch.call_args.kwargs["headers"] == {"apikey":"fake"}
        fetch.return_value = SimpleNamespace(status_code=503)
        assert not guest_chart_access.read_guest_modes()
