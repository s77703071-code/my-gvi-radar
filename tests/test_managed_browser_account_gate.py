"""Run the real Streamlit gate against an isolated, synthetic HTTPS broker."""
import time
from uuid import UUID

from streamlit.testing.v1 import AppTest

from test_server_side_session_probe import client, fixture_server, request, signin, tls_material
from zhengxu.account_view import ManagedBrowserSession
from zhengxu.foundation import ServiceReadError


GATE = """
import streamlit as st
from zhengxu.account_view import render_account_gate

account = render_account_gate(managed_session=st.session_state["qa_broker"])
st.text("私人區：" + str(account["id"]))
if "research_note_test" in st.session_state:
    st.text(st.session_state["research_note_test"])
"""


def gate(session, *, existing=None):
    ui = existing if existing is not None else AppTest.from_string(GATE)
    ui.session_state["qa_broker"] = session
    ui.run()
    assert not ui.exception
    return ui


def test_real_gate_restores_fresh_streamlit_sessions_and_checks_revocation(tls_material):
    with fixture_server(tls_material) as (site, tls, _):
        a, b = client(tls), client(tls)
        assert signin(a, site, "fake-a")[0] == 200
        assert signin(b, site, "fake-b")[0] == 200

        def broker(browser):
            def resolve():
                status, _, data = request(browser, site, "/account")
                if status == 401:
                    return None
                assert status == 200
                values = {"qa-a": (1, "qa-a"), "qa-b": (2, "qa-b")}
                local_id, name = values[data["subject"]]
                return {"id": local_id, "username": name, "supabase_user_id": str(UUID(int=local_id)),
                        "access_token": "synthetic-fixture-only", "access_expires_at": time.time() + 60}

            return ManagedBrowserSession(resolve, lambda: request(browser, site, "/logout", {})[0] == 200)

        a_session, b_session = broker(a), broker(b)
        original = gate(a_session)
        b_original = gate(b_session)
        for _ in range(5):
            assert gate(a_session).text[0].value == "私人區：1"
            assert gate(b_session).text[0].value == "私人區：2"

        original.session_state["research_note_test"] = "A 舊記錄"
        assert signin(a, site, "fake-b")[0] == 200
        gate(a_session, existing=original)
        assert [elem.value for elem in original.text] == ["私人區：2"]
        original.button(key="managed_browser_logout").click().run()
        assert not original.text
        assert not gate(a_session).text
        assert gate(b_session, existing=b_original).text[0].value == "私人區：2"


def test_provider_unavailable_or_unconfirmed_logout_never_shows_private_gate():
    account = {"id": 1, "username": "qa-a", "supabase_user_id": str(UUID(int=1)),
               "access_token": "synthetic", "access_expires_at": time.time() + 60}

    def outage():
        raise ServiceReadError(503)

    current = gate(ManagedBrowserSession(lambda: account, lambda: False))
    assert current.text[0].value == "私人區：1"
    current.button(key="managed_browser_logout").click().run()
    assert not current.text
    current.run()
    assert not current.text
    assert any("尚未確認伺服器端登出" in item.value for item in current.warning)

    unavailable = gate(ManagedBrowserSession(outage, lambda: True))
    assert not unavailable.text
    assert any("未載入私人資料" in item.value for item in unavailable.warning)

    expired = gate(ManagedBrowserSession(lambda: {**account, "access_expires_at": 1}, lambda: True))
    assert not expired.text
