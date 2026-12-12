"""Export the signed-in account's separate simulation ledgers and trade notes."""

from datetime import datetime, timedelta, timezone
import json

import streamlit as st

from .account_export import MAX_EXPORT_BYTES, export_json_value
from .account_paged_export import read_export_time, read_paged_account_records, render_paged_export_download
from .foundation import AccountScope, ServiceReadError, feature_enabled


EXPORT_SECTIONS = {
    "paper": ("常駐模擬", "GVI_PAPER_SIMULATION"),
    "competition": ("競賽", "GVI_SIMULATION_COMPETITION"),
    "competition-short": ("競賽空單", "GVI_ACCOUNT_COMPETITION_SHORT_EXPORT"),
    "real-journal": ("實際成交筆記", "GVI_TRADE_JOURNAL"),
}
RECORD_TYPES = {
    "paper": frozenset(("fill", "reward_capital", "trade_note")),
    "competition": frozenset(("fill", "reward_capital", "trade_note", "contest_ledger_at_export",
                              "contest_registration", "contest_picks", "contest_result",
                              "contest_ai_trade", "contest_ai_pick")),
    "competition-short": frozenset(("short_positions_at_export", "short_fill", "short_borrow_fee",
                                    "short_borrow_payment", "short_cash_distribution", "short_forced_cover",
                                    "short_cash_distribution_payment", "short_cover_deficit",
                                    "short_cover_deficit_payment", "trade_note")),
    "real-journal": frozenset(("trade_note",)),
}


def build_account_trade_export(account, section, dates, page):
    procedure = ("gvi_export_own_competition_short_activity" if section == "competition-short"
                 else "gvi_export_own_trade_activity")
    scope, now, start, end, data = read_paged_account_records(
        account, procedure, RECORD_TYPES, section, dates, page,
    )
    include_notes = data.get("includes_trade_notes")
    paper = data.get("paper_snapshot")
    if type(include_notes) is not bool or (paper is not None and (section != "paper" or not isinstance(paper, dict))):
        raise ServiceReadError()
    if not include_notes and any(item["type"] == "trade_note" for item in data["records"]):
        raise ServiceReadError()
    document = {
        "format": "zhengxu-account-trade-export", "schema_version": 1, "account_id": str(scope.cloud_id),
        "section": section, "read_at": read_export_time(data.get("read_at")).isoformat(),
        "selection": {"from": start.isoformat(), "before": end.isoformat(), "page": page},
        "includes_trade_notes": include_notes, "paper_snapshot": paper,
        "has_next": data["has_next"], "records": data["records"],
    }
    content = json.dumps(document, ensure_ascii=False, allow_nan=False, default=export_json_value,
                         separators=(",", ":")).encode("utf-8")
    if len(content) > MAX_EXPORT_BYTES:
        raise ValueError("這份檔案超過單次匯出上限，請縮短日期範圍。")
    name = f"zhengxu-account-{section}-{now:%Y%m%dT%H%M%SZ}-{page}.json"
    return name, content, data["has_next"]


def render_account_trade_export(account):
    if AccountScope.from_session(account).cloud_id is None:
        return
    options = [section for section, (_, flag) in EXPORT_SECTIONS.items() if feature_enabled(flag)]
    if not options:
        return
    with st.sidebar.expander("模擬、競賽與成交筆記匯出"):
        section = st.selectbox("資料類別", options, format_func=lambda item: EXPORT_SECTIONS[item][0],
                               key="account_trade_export_section")
        today = datetime.now(timezone.utc).date()
        dates = st.date_input("匯出紀錄日期（UTC）", value=(today - timedelta(days=29), today),
                              max_value=today, key="account_trade_export_dates")
        page = st.number_input("下載頁碼", min_value=1, max_value=10000, step=1, key="account_trade_export_page")
        if section == "paper":
            st.caption("檔案附匯出當下的虛擬現金與持倉。點數等獎勵注資各自列出。")
        if section == "competition":
            st.caption("競賽帳本按賽事開賽日納入。現金與持倉為匯出當下，成交與結算依各自記錄日期。")
        if section == "competition-short":
            st.caption("持倉按賽事開賽日納入，金額與待回補狀態為匯出當下。成交、費用與補償依各自記錄日期。")
            st.caption("成交以操作識別對回事後日誌。日誌依保存日期匯出，需有交易日誌讀取權限。")
        render_paged_export_download(build_account_trade_export, account, section, dates, page,
                                     key="account_trade_export_fetch", subject="交易資料")
