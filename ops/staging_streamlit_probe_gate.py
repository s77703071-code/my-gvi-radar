"""Restricted localhost witness for the real staging Auth; not a website entry point."""
import streamlit as st

from ops import staging_streamlit_sessions as staged
from zhengxu.account_view import ManagedBrowserSession, render_account_gate
from zhengxu.foundation import ServiceReadError

broker = getattr(staged, "_operator_probe", None)
if not isinstance(broker, staged.StagingSessions):
    st.stop()

handle = st.context.cookies.get(staged.COOKIE)
account = render_account_gate(managed_session=ManagedBrowserSession(
    lambda: broker.resolve(handle), lambda: broker.revoke(handle),
))
try:
    broker.read_watchlist_size(account)
except ServiceReadError:
    st.error("隔離自選股唯讀驗證失敗。")
    st.stop()
st.text(f"QA-OWNED-{account['id']}")
