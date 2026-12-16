"""Load and explicitly save an account's radar/workbench watchlist."""

from hashlib import sha256
import re

import streamlit as st

from .foundation import AccountScope, ServiceReadError, feature_enabled
from .market_data import AUTO_TW_UNIVERSE, AUTO_US_UNIVERSE, STOCK_NAME_MAP, TRADER_WATCHLIST_DEFAULTS, canonical_watch_symbol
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


def canonical_watchlist_slots(values):
    seen = set()
    result = []
    for raw in normalize_codes(values):
        symbol = canonical_watch_symbol(raw)
        result.append(symbol if symbol not in seen else "")
        seen.add(symbol)
    return tuple(result)


def unique_watchlist_codes(codes):
    return tuple(dict.fromkeys(symbol for code in codes if (symbol := canonical_watch_symbol(code))))


def _watchlist_confirmation(state, codes):
    previous = set(unique_watchlist_codes(state["saved"]))
    proposed = unique_watchlist_codes(codes)
    known_stock_codes = set(STOCK_NAME_MAP) | set(AUTO_TW_UNIVERSE) | set(AUTO_US_UNIVERSE)
    unknown = tuple(code for code in proposed if code not in previous and code not in known_stock_codes)
    clears = bool(previous and not proposed)
    return unknown, clears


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
    codes = canonical_watchlist_slots(values)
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
    draft = tuple(st.session_state.get(_CODES, ()))
    if draft != state["saved"]:
        try:
            equivalent = canonical_watchlist_slots(draft) == state["saved"]
        except ValueError:
            equivalent = False
        if not equivalent:
            return "與三雷達共用；目前有尚未儲存的變更。"
    return "與三雷達共用；已儲存的自選股會在重新登入後載入。"


def render_watchlist_save(account, codes):
    state = st.session_state.get(_STATE)
    if state is None or not feature_enabled("GVI_ACCOUNT_WATCHLIST"):
        st.caption(watchlist_description())
        return
    if state["notice"]:
        st.warning(state["notice"])
    if message := state.pop("save_succeeded", None):
        st.success(message)
    if state["revision"] is None:
        st.button("重新載入雲端清單（會以雲端內容取代草稿）",
                  key="trader_watchlist_reload", on_click=_reload, args=(account,))
        return
    try:
        raw_codes = normalize_codes(codes)
        codes = canonical_watchlist_slots(raw_codes)
    except ValueError as error:
        st.warning(f"草稿尚不能儲存：{error}")
        return
    aliases = tuple(dict.fromkeys(code for code in raw_codes if code != canonical_watch_symbol(code)))
    if aliases:
        st.caption("辨識為同一標的：" + "、".join(f"{code} → {canonical_watch_symbol(code)}" for code in aliases))
    draft_count = len(unique_watchlist_codes(codes))
    saved_count = len(unique_watchlist_codes(state["saved"]))
    if state["revision"] == 0:
        st.caption(f"草稿可掃描 {draft_count} 檔（去重）｜尚未儲存雲端清單，初次登入預設 {saved_count} 檔。")
    else:
        st.caption(f"草稿可掃描 {draft_count} 檔（去重）｜雲端已儲存 {saved_count} 檔（去重）。")
    unknown, clears = _watchlist_confirmation(state, codes)
    confirmed = True
    if unknown or clears:
        # A confirmation applies to this exact revision, account and draft, not the next edit.
        check_id = sha256(repr((state["owner"], state["revision"], codes)).encode()).hexdigest()[:20]
        if unknown:
            st.warning("不在內建名單，尚未核對是否可取得行情：" + "、".join(unknown))
            confirm_label = "確認保留這些尚未核對的代碼"
        else:
            st.warning(f"儲存後會清空原有的 {saved_count} 檔雲端自選股。私人研究備註不會被刪除。")
            confirm_label = "確認清空我的雲端自選股"
        confirmed = st.checkbox(confirm_label, key=f"trader_watchlist_confirm_{check_id}")
    can_save = codes != state["saved"] and confirmed
    clicked = st.button("儲存自選股到我的帳號", key="trader_watchlist_save", disabled=not can_save)
    if not clicked or not can_save:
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
            st.session_state[_CODES] = list(state["saved"])
            if raw_codes != state["saved"]:
                st.session_state[_SYNC] = True
                state["save_succeeded"] = "自選股已儲存到帳號，已統一並去重代碼。"
            else:
                state["save_succeeded"] = "自選股已儲存到帳號。"
            st.rerun()
