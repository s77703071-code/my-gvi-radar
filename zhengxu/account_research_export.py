"""Download a bounded portion of the signed-in account's saved research."""

from datetime import datetime, time, timedelta, timezone
import json
from time import monotonic
from uuid import UUID

import streamlit as st

from .account_export import MAX_EXPORT_BYTES, export_json_value
from .account_paged_export import read_export_time, read_paged_account_records, render_paged_export_download
from .accounts import read_own_auth_profile
from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .portfolio import _render_portfolio_export_link
from .research_journal import read_research_journal, read_strategy_archive
from .simulation_api import request_simulation_rpc


MAX_PORTIONS = 10
MAX_PREPARATION_SECONDS = 35
JOB_SECTIONS = {"背景回測與失敗紀錄": "backtest", "背景研究解讀": "research-ai"}
JOB_TYPES = {"backtest": frozenset(("strategy_job", "strategy_failure")), "research-ai": frozenset(("explanation_job",))}


def _saved_at(value):
    try:
        timestamp = datetime.fromisoformat(value)
    except (ValueError, TypeError) as error:
        raise ServiceReadError() from error
    if timestamp.utcoffset() is None:
        raise ServiceReadError()
    return timestamp


def _identifier(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as error:
        raise ServiceReadError() from error


def _research_portions(account, date_window, include_evidence, deadline):
    start, until = date_window
    seen = set()
    for offset in range(0, MAX_PORTIONS * 30, 30):
        if monotonic() >= deadline:
            raise ValueError("準備時間過長，請縮短日期範圍。")
        page = read_research_journal(account, day_range=date_window, offset=offset)
        for row in page:
            identifier = _identifier(row.get("run_id"))
            saved = _saved_at(row.get("saved_at"))
            if identifier in seen or not start <= saved < until:
                raise ServiceReadError()
            seen.add(identifier)
            archive = None
            digest = row["snapshot"].get("strategy_archive")
            if digest is not None and include_evidence:
                if monotonic() >= deadline:
                    raise ValueError("準備時間過長，請縮短日期範圍。")
                archive = read_strategy_archive(account, identifier)
                if archive is None or archive["record"].get("input_digest") != digest:
                    raise ServiceReadError()
            yield {**row, "strategy_evidence": archive} if include_evidence else row
        if len(page) < 30:
            return
    if monotonic() >= deadline:
        raise ValueError("準備時間過長，請縮短日期範圍。")
    if read_research_journal(account, day_range=date_window, offset=MAX_PORTIONS * 30):
        raise ValueError("這段期間的研究紀錄太多，請縮短日期範圍。")


def _replay_portions(account, page_number, start, end, deadline):
    page = request_simulation_rpc(account, "gvi_replay_list_journals", {"p_page": page_number - 1})
    if not isinstance(page, list) or len(page) > 20:
        raise ServiceReadError()
    records = page[start - 1:end]
    seen = set()
    for row in records:
        if monotonic() >= deadline:
            raise ValueError("準備時間過長，請減少本次下載筆數。")
        if not isinstance(row, dict):
            raise ServiceReadError()
        identifier = _identifier(row.get("id"))
        if identifier in seen:
            raise ServiceReadError()
        seen.add(identifier)
        _saved_at(row.get("saved_at"))
        snapshot = request_simulation_rpc(account, "gvi_replay_read_journal", {"p_id": identifier})
        if (not isinstance(snapshot, dict) or snapshot.get("environment") != "historical_replay"
                or snapshot.get("symbol") != row.get("symbol")
                or snapshot.get("last_observed_on") != row.get("observed_on")):
            raise ServiceReadError()
        yield {"id": identifier, "saved_at": row["saved_at"], "snapshot": snapshot}
    if monotonic() >= deadline:
        raise ValueError("準備時間過長，請減少本次下載筆數。")
    if request_simulation_rpc(account, "gvi_replay_list_journals", {"p_page": page_number - 1}) != page:
        raise ValueError("下載期間重播清單有更新，請重新準備。")


def build_account_research_export(account, *, dates=None, replay=None, include_evidence=True, now=None):
    scope = AccountScope.from_session(account)
    read_own_auth_profile(account)
    deadline = monotonic() + MAX_PREPARATION_SECONDS
    now = now or datetime.now(timezone.utc)
    if dates is not None and replay is None:
        start, end = dates
        if end < start or end > now.date():
            raise ValueError("請選取有效的 UTC 日期範圍。")
        saved_since = datetime.combine(start, time.min, timezone.utc)
        saved_until = min(datetime.combine(end + timedelta(days=1), time.min, timezone.utc), now)
        selector = {"saved_from_utc": saved_since.isoformat(), "saved_before_utc": saved_until.isoformat(),
                    "includes_strategy_evidence": include_evidence}
        rows = _research_portions(account, (saved_since, saved_until), include_evidence, deadline)
        kind = "research"
    elif replay is not None and dates is None:
        page, start, end = replay
        if not (1 <= page <= 1001 and 1 <= start <= end <= 20):
            raise ValueError("請選取有效的重播頁碼與筆數。")
        selector = {"page": page, "first_row": start, "last_row": end}
        rows = _replay_portions(account, page, start, end, deadline)
        kind = "replay"
    else:
        raise ValueError("請選擇一種資料匯出。")

    document = {
        "format": f"zhengxu-account-{kind}-export", "schema_version": 1,
        "exported_at_utc": now.isoformat(), "account_id": str(scope.cloud_id),
        "selection": selector, "decimal_values": "exact_numbers_as_strings", "records": [],
    }
    def encode(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False, default=export_json_value,
                          separators=(",", ":")).encode("utf-8")

    size = len(encode(document))
    for row in rows:
        size += len(encode(row)) + bool(document["records"])
        if size > MAX_EXPORT_BYTES:
            raise ValueError("這份檔案超過單次匯出上限，請減少選取範圍。")
        document["records"].append(row)
    return f"zhengxu-account-{kind}-{now:%Y%m%dT%H%M%SZ}.json", encode(document)


def build_account_research_job_export(account, section, dates, page):
    scope, now, start, end, data = read_paged_account_records(
        account, "gvi_export_own_research_jobs", JOB_TYPES, section, dates, page,
    )
    document = {
        "format": "zhengxu-account-research-jobs-export", "schema_version": 1, "account_id": str(scope.cloud_id),
        "section": section, "read_at": read_export_time(data.get("read_at")).isoformat(),
        "selection": {"from": start.isoformat(), "before": end.isoformat(), "page": page},
        "has_next": data["has_next"], "records": data["records"],
    }
    content = json.dumps(document, ensure_ascii=False, allow_nan=False, default=export_json_value,
                         separators=(",", ":")).encode("utf-8")
    if len(content) > MAX_EXPORT_BYTES:
        raise ValueError("這份檔案超過單次匯出上限，請縮短日期範圍。")
    return f"zhengxu-account-{section}-{now:%Y%m%dT%H%M%SZ}-{page}.json", content, data["has_next"]


def render_account_research_export(account):
    if AccountScope.from_session(account).cloud_id is None:
        return
    options = []
    if feature_enabled("GVI_RESEARCH_JOURNAL"):
        options.append("研究日誌與策略證據")
    if feature_enabled("GVI_REPLAY_JOURNAL"):
        options.append("歷史重播日誌")
    if feature_enabled("GVI_ACCOUNT_RESEARCH_JOBS_EXPORT"):
        options.extend(JOB_SECTIONS)
    if not options:
        return
    with st.sidebar.expander("研究及重播資料匯出"):
        selected = st.selectbox("資料來源", options, key="account_research_export_kind")
        today = datetime.now(timezone.utc).date()
        if selected in JOB_SECTIONS:
            dates = st.date_input("背景紀錄日期（UTC）", value=(today - timedelta(days=29), today),
                                  max_value=today, key="account_research_jobs_export_dates")
            page = st.number_input("下載頁碼", min_value=1, max_value=10000, step=1,
                                   key="account_research_jobs_export_page")
            render_paged_export_download(build_account_research_job_export, account, JOB_SECTIONS[selected],
                                         dates, page, key="account_research_jobs_export", subject="背景研究資料")
            return
        if selected == "研究日誌與策略證據":
            value = st.date_input("研究資料保存日期（UTC）", value=(today - timedelta(days=29), today),
                                  max_value=today, key="account_research_export_days")
            include_evidence = False
            if feature_enabled("GVI_RESEARCH_STRATEGY_ARCHIVE"):
                include_evidence = st.checkbox("包含策略證據", value=True, key="account_research_export_evidence")
            parameters = None
            if isinstance(value, (list, tuple)) and len(value) == 2:
                parameters = {"dates": value, "include_evidence": include_evidence}
        else:
            page = st.number_input("重播清單頁碼", min_value=1, max_value=1001, step=1,
                                   key="account_research_export_page")
            window = st.slider("此頁的紀錄範圍", min_value=1, max_value=20, value=(1, 1),
                               key="account_research_export_rows")
            parameters = {"replay": (page, *window)}
        if st.button("準備研究資料 JSON", key="account_research_export_fetch", disabled=parameters is None):
            try:
                filename, content = build_account_research_export(account, **parameters)
            except (ServiceReadError, ValueError) as error:
                known = ("準備時間過長", "這段期間", "下載期間", "這份檔案")
                st.warning(str(error) if str(error).startswith(known) else
                           failure_message(error, "目前無法核對所選資料，請稍後再試。"))
            except Exception:
                st.error("暫時無法下載，請重新登入後再試。")
            else:
                _render_portfolio_export_link(filename, content, label="下載所選研究資料（JSON）",
                                              title="研究資料匯出")
