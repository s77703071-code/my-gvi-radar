"""Compact radar watchlist editor. Only changes the session draft."""

import streamlit as st

from .account_watchlist import render_watchlist_save
from .market_data import canonical_watch_symbol, TRADER_WATCHLIST_DEFAULTS

_CODES = "trader_watchlist_values"
_SYNC = "trader_watchlist_sync_needed"
_OPEN = "trader_watchlist_editor_open"
_ADD = "trader_watchlist_add_open"
_NEW = "trader_watchlist_new_code"
_LIMIT = len(TRADER_WATCHLIST_DEFAULTS)


def _slot_key(index):
    return f"trader_watch_ticker_{index + 1}"


def _draft():
    return list(st.session_state.get(_CODES, TRADER_WATCHLIST_DEFAULTS))


def _close_editor():
    st.session_state[_OPEN] = False
    st.session_state[_ADD] = False
    st.session_state.pop(_NEW, None)


def _edit(index):
    values = _draft()
    values[index] = st.session_state[_slot_key(index)].strip().upper()
    st.session_state[_CODES] = values


def _remove(index):
    values = _draft()
    values[index] = ""
    st.session_state[_CODES] = values
    st.session_state.pop(_slot_key(index), None)


def _add():
    values = _draft()
    code = st.session_state.get(_NEW, "").strip().upper()
    if code and "" in values:
        index = values.index("")
        st.session_state.pop(_slot_key(index), None)
        values[index] = code
        st.session_state[_CODES] = values
        st.session_state[_ADD] = False
        st.session_state.pop(_NEW, None)


def render_watchlist_editor(account):
    """Keep the fixed-length storage shape without showing empty inputs."""
    values = _draft()
    if st.session_state.pop(_SYNC, False):
        # External additions, cloud reload, or normalization on save.
        for index in range(_LIMIT):
            st.session_state.pop(_slot_key(index), None)
        st.session_state[_ADD] = False
        st.session_state.pop(_NEW, None)

    symbols = [s for raw in values if (s := canonical_watch_symbol(raw))]
    unique = list(dict.fromkeys(symbols))
    st.markdown(f"#### 自訂觀察 · {len(unique)} 檔")
    if unique:
        # Inline code labels wrap naturally. User input isn't interpreted as Markdown.
        labels = [s.replace(chr(96), "｀").replace("\\", "＼") for s in unique]
        st.markdown(" · ".join(f"`{label}`" for label in labels))
    else:
        st.caption("草稿沒有標的。可點「編輯清單」新增。")

    if not st.session_state.get(_OPEN):
        st.button("編輯清單", key="trader_watchlist_edit",
                  on_click=lambda: st.session_state.update({_OPEN: True}))
    else:
        st.button("完成編輯", key="trader_watchlist_done", on_click=_close_editor)
        st.caption("可逐筆修改或移除；按「儲存自選股到我的帳號」才會更新雲端。")
        for index, raw in enumerate(values):
            if not raw:
                continue
            entry, remove = st.columns([3, 2], vertical_alignment="bottom")
            with entry:
                st.text_input(f"觀察代碼 {index + 1}", value=raw, key=_slot_key(index),
                              on_change=_edit, args=(index,))
            with remove:
                st.button(f"移除第 {index + 1} 檔", key=f"trader_watchlist_remove_{index + 1}",
                          on_click=_remove, args=(index,))
        if "" not in values:
            st.caption(f"已達 {_LIMIT} 檔上限，可先移除一檔。")
        elif st.session_state.get(_ADD):
            with st.form("trader_watchlist_add_form"):
                st.text_input("新增觀察代碼", key=_NEW, placeholder="例如 2330.TW 或 NVDA")
                st.form_submit_button("加入草稿", on_click=_add)
            st.button("取消新增", key="trader_watchlist_cancel_add",
                      on_click=lambda: st.session_state.update({_ADD: False}))
        else:
            st.button("新增標的", key="trader_watchlist_add",
                      on_click=lambda: st.session_state.update({_ADD: True}))

    render_watchlist_save(account, values)
    duplicates = tuple(dict.fromkeys(s for s in symbols if symbols.count(s) > 1))
    if duplicates:
        st.caption("掃描會自動略過重複代碼：" + "、".join(duplicates))
    return unique
