"""Export the signed-in account's membership and education records."""

from datetime import datetime, timedelta, timezone
import json

import streamlit as st

from .account_export import MAX_EXPORT_BYTES
from .account_paged_export import read_export_time, read_paged_account_records, render_paged_export_download
from .foundation import AccountScope, ServiceReadError, feature_enabled


SECTIONS = {
    "benefits": ("會員期限與權益帳本", frozenset(("grant", "point_entry", "point_allocation", "credit_entry"))),
    "store": ("點數與序號兌換紀錄", frozenset(("redemption",))),
    "education": ("課程、答題與學習獎勵", frozenset(("lesson_progress", "lesson_attempt", "lesson_reward"))),
}


RECORD_TYPES = {section: option[1] for section, option in SECTIONS.items()}


def build_account_membership_export(account, section, dates, page):
    scope, now, start, end, data = read_paged_account_records(
        account, "gvi_export_own_membership_records", RECORD_TYPES, section, dates, page,
    )
    membership = data.get("membership")
    if membership is not None:
        if section != "benefits" or not isinstance(membership, dict) or set(membership) != {"membership_until"}:
            raise ServiceReadError()
        if membership["membership_until"] is not None:
            read_export_time(membership["membership_until"])
    exported = {
        "format": "zhengxu-account-membership-export",
        "schema_version": 1,
        "account_id": str(scope.cloud_id),
        "section": section,
        "read_at": read_export_time(data.get("read_at")).isoformat(),
        "selection": {"from": start.isoformat(), "before": end.isoformat(), "page": page},
        "has_next": data["has_next"],
        "membership": membership,
        "records": data["records"],
    }
    content = json.dumps(exported, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(content) > MAX_EXPORT_BYTES:
        raise ValueError("這份檔案超過單次匯出上限，請縮短日期範圍。")
    name = f"zhengxu-account-{section}-{now:%Y%m%dT%H%M%SZ}-{page}.json"
    return name, content, data["has_next"]


def render_account_membership_export(account):
    if AccountScope.from_session(account).cloud_id is None:
        return
    options = ["benefits"]
    if feature_enabled("GVI_MEMBER_STORE"):
        options.append("store")
    if feature_enabled("GVI_EDUCATION"):
        options.append("education")
    with st.sidebar.expander("會員及學習資料匯出"):
        section = st.selectbox("匯出項目", options, format_func=lambda option: SECTIONS[option][0],
                               key="account_membership_export_section")
        today = datetime.now(timezone.utc).date()
        dates = st.date_input("紀錄日期（UTC）", value=(today - timedelta(days=29), today),
                              max_value=today, key="account_membership_export_dates")
        page = st.number_input("匯出頁碼", min_value=1, max_value=10000, step=1,
                               key="account_membership_export_page")
        render_paged_export_download(build_account_membership_export, account, section, dates, page,
                                     key="account_membership_export_fetch", subject="會員資料")
