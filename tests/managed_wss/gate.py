"""Streamlit-side of the loopback-only managed authentication fixture."""
import streamlit as st
from fixture_state import COOKIE, resolve, revoke
from zhengxu.account_view import ManagedBrowserSession, render_account_gate

incoming = st.context.cookies.get(COOKIE)
account = render_account_gate(managed_session=ManagedBrowserSession(lambda:resolve(incoming), lambda:revoke(incoming)))
st.text(f"PRIVATE-QA-{account['id']}")
