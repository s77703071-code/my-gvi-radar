"""Validate the common contract of an account-owned paged export."""

from datetime import datetime, time, timedelta, timezone

import streamlit as st

from .accounts import read_own_auth_profile
from .foundation import AccountScope, ServiceReadError, failure_message
from .portfolio import _render_portfolio_export_link
from .simulation_api import request_simulation_rpc


def read_export_time(value):
    try:
        timestamp = datetime.fromisoformat(value)
    except (ValueError, TypeError) as error:
        raise ServiceReadError() from error
    if timestamp.utcoffset() is None:
        raise ServiceReadError()
    return timestamp


def read_paged_account_records(account, procedure, record_types, section, dates, page):
    scope = AccountScope.from_session(account)
    read_own_auth_profile(account)
    first, last = dates
    now = datetime.now(timezone.utc)
    if (section not in record_types or type(page) is not int or not 1 <= page <= 10000
            or last < first or last > now.date() or (last - first).days >= 370):
        raise ValueError("請核對匯出期間及頁碼。")
    start = datetime.combine(first, time.min, timezone.utc)
    end = datetime.combine(last + timedelta(days=1), time.min, timezone.utc)
    data = request_simulation_rpc(account, procedure, {
        "p_section": section, "p_from": start.isoformat(), "p_before": end.isoformat(), "p_page": page,
    })
    if (not isinstance(data, dict) or data.get("account_id") != str(scope.cloud_id)
            or data.get("section") != section or data.get("page") != page
            or read_export_time(data.get("from")) != start or read_export_time(data.get("before")) != end
            or type(data.get("has_next")) is not bool
            or not isinstance(data.get("records"), list) or len(data["records"]) > 100
            or (data["has_next"] and len(data["records"]) != 100)):
        raise ServiceReadError()

    for record in data["records"]:
        if (not isinstance(record, dict) or record.get("type") not in record_types[section]
                or not isinstance(record.get("record"), dict)
                or not start <= read_export_time(record.get("occurred_at")) < end):
            raise ServiceReadError()

    return scope, now, start, end, data


def render_paged_export_download(build, account, section, dates, page, *, key, subject):
    if not st.button(f"準備{subject} JSON", key=key, disabled=len(dates) != 2):
        return
    try:
        name, content, more = build(account, section, dates, page)
    except ServiceReadError as error:
        st.warning(failure_message(error, f"目前無法核對所選的{subject}。"))
    except ValueError as error:
        message = str(error)
        st.warning(message if message.startswith(("請核對匯出", "這份檔案超過"))
                   else f"目前無法核對所選的{subject}。")
    except Exception:
        st.error("暫時無法下載，請重新登入後再試。")
    else:
        _render_portfolio_export_link(name, content, label=f"下載所選{subject}（JSON）", title=f"{subject}匯出")
        if more:
            st.caption("同一日期範圍還有下一頁。")
