"""Export an account's own social content and saved notification receipts."""

from datetime import datetime, timedelta, timezone
import json

import streamlit as st

from .account_export import MAX_EXPORT_BYTES
from .account_paged_export import read_export_time, read_paged_account_records, render_paged_export_download
from .foundation import AccountScope, ServiceReadError, feature_enabled


EXPORT_SECTIONS = {
    "community": ("社群發文、回覆與公告", "GVI_COMMUNITY"),
    "notifications": ("通知與公告閱讀紀錄", "GVI_NOTIFICATIONS"),
}
RECORD_TYPES = {
    "community": frozenset(("post", "post_state", "announcement")),
    "notifications": frozenset(("announcement_read", "notification_read")),
}


def build_account_community_export(account, section, dates, page):
    scope, now, start, end, data = read_paged_account_records(
        account, "gvi_export_own_community_activity", RECORD_TYPES, section, dates, page,
    )
    alias = data.get("community_alias")
    if alias is not None and (section != "community" or not isinstance(alias, str)):
        raise ServiceReadError()
    document = {
        "format": "zhengxu-account-community-export", "schema_version": 1, "account_id": str(scope.cloud_id),
        "section": section, "read_at": read_export_time(data.get("read_at")).isoformat(),
        "selection": {"from": start.isoformat(), "before": end.isoformat(), "page": page},
        "community_alias": alias, "has_next": data["has_next"], "records": data["records"],
    }
    content = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(content) > MAX_EXPORT_BYTES:
        raise ValueError("這份檔案超過單次匯出上限，請縮短日期範圍。")
    name = f"zhengxu-account-{section}-{now:%Y%m%dT%H%M%SZ}-{page}.json"
    return name, content, data["has_next"]


def render_account_community_export(account):
    if AccountScope.from_session(account).cloud_id is None:
        return
    options = [section for section, (_, flag) in EXPORT_SECTIONS.items() if feature_enabled(flag)]
    if not options:
        return
    with st.sidebar.expander("社群及通知資料匯出"):
        section = st.selectbox("匯出來源", options, format_func=lambda item: EXPORT_SECTIONS[item][0],
                               key="account_community_export_section")
        today = datetime.now(timezone.utc).date()
        dates = st.date_input("社群紀錄日期（UTC）", value=(today - timedelta(days=29), today),
                              max_value=today, key="account_community_export_dates")
        page = st.number_input("匯出頁次", min_value=1, max_value=10000, step=1,
                               key="account_community_export_page")
        if section == "notifications":
            st.caption("匯出已保存的閱讀紀錄。通知所對應的個人研究、競賽及點數資料可各自下載。")
        render_paged_export_download(build_account_community_export, account, section, dates, page,
                                     key="account_community_export_fetch", subject="社群與通知資料")
