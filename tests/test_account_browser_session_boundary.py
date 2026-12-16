from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from zhengxu import account_view
from zhengxu.foundation import ServiceReadError

GATE = """
import streamlit as st
from zhengxu.account_view import render_account_gate
auth_user = render_account_gate()
st.text("驗收用私人帳號區：" + str(auth_user["id"]))
"""


def test_guard_retry_rechecks_and_never_exposes_private_view_during_outage():
    guard_calls = []
    deny_temporarily = True

    def guard(account, route, payload):
        assert route == "gvi_account_session_check"
        guard_calls.append(account["id"])
        if deny_temporarily:
            raise ServiceReadError(503)
        return True

    with (
        patch.object(account_view, "feature_enabled", side_effect=lambda name: name == "GVI_ACCOUNT_SESSION_GUARD"),
        patch.object(account_view, "request_simulation_rpc", side_effect=guard),
        patch.object(account_view, "_render_account_exports"),
    ):
        ui = AppTest.from_string(GATE)
        ui.session_state["auth_user"] = {"id": 17, "username": "test"}
        ui.run()
        assert not ui.exception
        assert not ui.text
        assert ui.session_state["auth_user"]["id"] == 17
        assert guard_calls == [17]
        ui.button(key="account_session_guard_retry").click().run()
        assert not ui.text
        assert guard_calls == [17, 17]
        deny_temporarily = False
        ui.button(key="account_session_guard_retry").click().run()
        assert not ui.exception
        assert guard_calls == [17, 17, 17]
        assert ui.text[0].value == "驗收用私人帳號區：17"


def test_fresh_connection_remains_signed_out_even_after_another_session_passed_guard():
    with (
        patch.object(account_view, "feature_enabled", return_value=False),
        patch.object(account_view, "_render_account_exports"),
        patch.object(account_view, "_render_public_information"),
        patch.object(account_view, "_refresh_account_session") as refresh,
    ):
        existing = AppTest.from_string(GATE)
        existing.session_state["auth_user"] = {"id": 17, "username": "test"}
        existing.run()
        assert existing.text[0].value == "驗收用私人帳號區：17"
        assert any("重新整理網頁會要求再登入" in item.value for item in existing.sidebar.caption)
        fresh = AppTest.from_string(GATE).run()
        assert not fresh.exception
        assert fresh.button(key="open_account_login")
        assert not fresh.text
        refresh.assert_not_called()
