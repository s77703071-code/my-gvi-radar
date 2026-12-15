"""Load and explicitly save an account's radar/workbench watchlist."""

import re

import streamlit as st

from .foundation import AccountScope, ServiceReadError, feature_enabled
from .market_data import TRADER_WATCHLIST_DEFAULTS
from .simulation_api import request_simulation_rpc

_STATE = "trader_watchlist_cloud_state"
_CODES = "trader_watchlist_values"
_SYNC = "trader_watchlist_sync_needed"
_SYMBOL = re.compile(r"(?:[A-Z0-9][A-Z0-9.=^-]{0,23}|\^[A-Z0-9][A-Z0-9.=^-]{0,22})")


def normalize_codes(values):
    if not isinstance(values, (list, tuple)) or len(values) != 12:
        raise ValueError("Expected 12 watchlist slots")
    result = []
    for index, value in enumerate(values, 1):
        if not isinstance(value, str):
            raise ValueError(f"第 {index} 格股票代碼格式錯誤。")
        code = value.strip().upper()
        if code and not _SYMBOL.fullmatch(code):
            raise ValueError(f"第 {index} 格股票代碼格式錯誤。")
        result.append(code)
    return tuple(result)


def read_watchlist(account, *, rpc=request_simulation_rpc):
    receipt = rpc(account, "gvi_read_account_watchlist", {})
    if not isinstance(receipt, dict) or type(receipt.get("revision")) is not int:
        raise ValueError("Invalid watchlist response")
    version, values = receipt["revision"], receipt.get("codes")
    if version == 0 and values is None:
        return version, TRADER_WATCHLIST_DEFAULTS
    if not 0 < version < 9007199254740991 or not isinstance(values, list):
        raise ValueError("Invalid watchlist revision")
    return version, normalize_codes(values)


def save_watchlist(account, values, revision, *, rpc=request_simulation_rpc):
    codes = normalize_codes(values)
    receipt = rpc(account, "gvi_save_account_watchlist", {
        "p_codes": list(codes), "p_revision": revision,
    })
    if receipt == {"status": "conflict"}:
        return None
    if receipt != {"status": "saved", "revision": revision + 1}:
        raise ServiceReadError()
    return revision + 1, codes


def _load(account, owner):
    state = {"owner": owner, "revision": None, "notice": ""}
    try:
        state["revision"], state["saved"] = read_watchlist(account)
    except (ValueError, ServiceReadError):
        state["notice"] = "雲端清單暫時無法讀取。草稿可暫留本次登入，但不會覆蓋雲端。"
    else:
        st.session_state[_CODES] = list(state["saved"])
        st.session_state[_SYNC] = True
    st.session_state[_STATE] = state


def init_account_watchlist(account):
    if not feature_enabled("GVI_ACCOUNT_WATCHLIST"):
        return
    scope = AccountScope.from_session(account)
    if scope.cloud_id is None:
        return
    if st.session_state.get(_STATE, {}).get("owner") != scope:
        for key in list(st.session_state):
            if key.startswith(("trader_watchlist_", "trader_watch_ticker_")):
                st.session_state.pop(key, None)
        _load(account, scope)


def _reload(account):
    _load(account, AccountScope.from_session(account))


def watchlist_description():
    state = st.session_state.get(_STATE)
    if state is None or not feature_enabled("GVI_ACCOUNT_WATCHLIST"):
        return "與三雷達共用；這個帳號尚未啟用雲端自選股，本次編輯登出不保留。"
    if state["revision"] is None:
        return "雲端清單暫讀不到，顯示本次草稿或預設代碼。"
    if tuple(st.session_state.get(_CODES, ())) != state["saved"]:
        return "與三雷達共用；目前有尚未儲存的變更。"
    return "與三雷達共用；已儲存的自選股會在重新登入後載入。"


def render_watchlist_save(account, codes):
    state = st.session_state.get(_STATE)
    if state is None or not feature_enabled("GVI_ACCOUNT_WATCHLIST"):
        st.caption(watchlist_description())
        return
    if state["notice"]:
        st.warning(state["notice"])
    if state["revision"] is None:
        st.button("重新載入雲端清單（會以雲端內容取代草稿）",
                  key="trader_watchlist_reload", on_click=_reload, args=(account,))
        return
    if not st.button("儲存自選股到我的帳號", key="trader_watchlist_save",
                     disabled=tuple(codes) == state["saved"]):
        return
    try:
        saved = save_watchlist(account, codes, state["revision"])
    except ValueError:
        st.error("未儲存，請核對各格股票代碼格式。")
    except ServiceReadError:
        state["notice"] = "未能確認是否已儲存。請先重新載入雲端清單再修改，避免覆蓋。"
        state["revision"] = None
        st.rerun()
    else:
        if saved is None:
            state["notice"] = "另一個頁面已更新清單，這次未覆蓋雲端。請先重新載入。"
            state["revision"] = None
            st.rerun()
        else:
            state["revision"], state["saved"] = saved
            st.success("自選股已儲存到帳號。")
