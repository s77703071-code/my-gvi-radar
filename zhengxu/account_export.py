"""Build a private export of the account profile and existing portfolio records."""

from datetime import datetime, timezone
from decimal import Decimal
import json

import streamlit as st

from .accounts import _profile_display_name, _stable_local_user_id, read_own_auth_profile
from .foundation import AccountScope
from .portfolio import (
    _is_portfolio_pilot,
    _read_pilot_correction_history,
    _read_portfolio_pilot,
    _render_portfolio_export_link,
    _validate_pilot_income_rows,
    _validate_pilot_trade_rows,
)
from .storage import _export_portfolio


MAX_EXPORT_BYTES = 2 * 1024 * 1024


def export_json_value(value):
    if isinstance(value, Decimal) and value.is_finite():
        return str(value)
    raise TypeError("Unsupported export field")


def build_account_portfolio_export(account):
    scope = AccountScope.from_session(account)
    profile = read_own_auth_profile(account)
    if scope.local_id != _stable_local_user_id(str(scope.cloud_id)):
        raise ValueError("本機帳本識別無法與登入帳號對帳。")
    _, local = _export_portfolio(scope.local_id)
    old_account = json.loads(local)
    cloud = None
    if _is_portfolio_pilot(account):
        holdings = _read_portfolio_pilot(account)
        holdings_time = datetime.now(timezone.utc).isoformat()
        _, income = _read_pilot_correction_history(account, "income", _validate_pilot_income_rows)
        income_time = datetime.now(timezone.utc).isoformat()
        _, trades = _read_pilot_correction_history(account, "trade", _validate_pilot_trade_rows)
        trades_time = datetime.now(timezone.utc).isoformat()
        if _read_portfolio_pilot(account) != holdings:
            raise ValueError("匯出期間雲端持倉或設定已有更新，請重新準備。")
        cloud = {
            "holdings": {"read_at_utc": holdings_time, "record": holdings},
            "investment_income": {"read_at_utc": income_time, "record": income},
            "executed_trades": {"read_at_utc": trades_time, "record": trades},
        }
    utc_now = datetime.now(timezone.utc)
    packet = {
        "format": "zhengxu-account-portfolio-export",
        "schema_version": 1,
        "exported_at_utc": utc_now.isoformat(),
        "profile": {"account_id": str(scope.cloud_id), "email": profile.get("email"),
                    "display_name": _profile_display_name(profile)},
        "local_portfolio": old_account,
        "cloud_portfolio_status": "available" if cloud is not None else "pilot_not_enabled",
        "cloud_portfolio": cloud,
    }
    content = json.dumps(packet, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    if len(content) > MAX_EXPORT_BYTES:
        raise ValueError("這份帳本超過單次匯出上限，請使用投資組合頁的分項下載。")
    return f"zhengxu-account-portfolio-{utc_now:%Y%m%dT%H%M%SZ}.json", content


def render_account_portfolio_export(account):
    if AccountScope.from_session(account).cloud_id is None:
        return
    with st.sidebar.expander("帳號與投資帳本匯出"):
        st.caption("包含登入帳號資料、本機投資組合，以及可取得的雲端投資帳本原件與更正紀錄。")
        if st.button("準備帳號與帳本 JSON", key="account_profile_export"):
            try:
                with st.spinner("正在核對帳號及讀取帳本…"):
                    filename, content = build_account_portfolio_export(account)
            except ValueError as error:
                message = str(error)
                known = ("本機帳本識別", "匯出期間", "這份帳本超過")
                st.warning(message if message.startswith(known) else "目前無法核對完整的帳本資料。")
            except Exception:
                st.error("暫時無法完成匯出。可重新登入後再試。")
            else:
                _render_portfolio_export_link(filename, content, label="下載我的帳號與帳本資料（JSON）",
                                              title="帳號與投資帳本匯出")
        st.caption("本檔供保存及核對。模擬、競賽、點數和研究日誌依各模組的流程處理。")
