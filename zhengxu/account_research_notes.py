"""Private research notes; kept separate from prices, transactions and positions."""
from decimal import Decimal
from math import isfinite

import streamlit as st

from .foundation import AccountScope, ServiceReadError, feature_enabled
from .market_data import canonical_watch_symbol
from .simulation_api import request_simulation_rpc

MAX_NOTE_LENGTH = 2000
EMPTY_NOTE = {"note": "", "target": None, "grid_low": None, "grid_high": None}


def validated_note(note, target, grid_low, grid_high):
    if not isinstance(note, str) or len(note) > MAX_NOTE_LENGTH:
        raise ValueError(f"備註最多 {MAX_NOTE_LENGTH:,} 字；未儲存，本次未變更已保存的備註。")
    for number in (target, grid_low, grid_high):
        if number is not None and (type(number) not in (int, float, Decimal)
                                   or not isfinite(number) or not 0 < number <= 1e9):
            raise ValueError("選填價格須大於零且不超過 10 億。")
    if ((grid_low is None) != (grid_high is None)
            or (grid_low is not None and grid_low >= grid_high)):
        raise ValueError("網格上下限須同時填寫，且下限小於上限。")
    return dict(note=note.strip(), target=target, grid_low=grid_low, grid_high=grid_high)


def _read_note(account, kind, item):
    row = request_simulation_rpc(account, "gvi_read_account_research_note",
                                 {"p_kind": kind, "p_item": item})
    if row is not None and (not isinstance(row, dict) or row.keys() != EMPTY_NOTE.keys()):
        raise ValueError("備註格式無法核對。")
    return None if row is None else validated_note(**row)


def _legacy_watch_item(item):
    bare, _, suffix = item.partition(".")
    if suffix in ("TW", "TWO") and bare.isascii() and bare.isdigit() and canonical_watch_symbol(bare) == item:
        return bare
    return None


def render_research_notes(account, kind, options):
    if not options or not account or not feature_enabled("GVI_ACCOUNT_RESEARCH_NOTES"):
        return
    scope = AccountScope.from_session(account)
    if scope.cloud_id is None:
        return
    prefix = f"research_note_{scope.local_id}:{scope.cloud_id}:{kind}:"
    if not st.checkbox("編輯私人研究備註", key=prefix + "open"):
        return
    item = st.selectbox("備註標的", tuple(options), format_func=options.__getitem__, key=prefix + "item")
    if kind == "watch":
        item = canonical_watch_symbol(item)
    canonical = item
    legacy = _legacy_watch_item(canonical) if kind == "watch" else None
    anchor = prefix + canonical + ":"
    resolution_key = anchor + "note_keys"
    if st.button("重新載入備註", key=anchor + "reload"):
        st.session_state.pop(resolution_key, None)
        st.session_state.pop(anchor + "which", None)
        for candidate in (canonical, legacy):
            if candidate is not None:
                for field in (*EMPTY_NOTE, "loaded"):
                    st.session_state.pop(prefix + candidate + ":" + field, None)

    probed = {}
    if legacy:
        if resolution_key not in st.session_state:
            try:
                probed = {candidate: _read_note(account, kind, candidate) for candidate in (canonical, legacy)}
            except (ServiceReadError, ValueError):
                st.warning("暫時無法核對現有與舊代碼備註，未變更已存資料。")
                return
            st.session_state[resolution_key] = tuple(candidate for candidate, row in probed.items() if row is not None)
        existing = st.session_state[resolution_key]
        if len(existing) == 2:
            st.warning("完整代碼與舊裸代碼各有備註，兩筆都保留。請選擇要編輯的一筆。")
            item = st.selectbox("選擇備註版本", existing, index=None, key=anchor + "which",
                                format_func=lambda code: f"{code}（{'舊裸代碼' if code == legacy else '完整代碼'}）")
            if item is None:
                return
        elif existing == (legacy,):
            item = legacy
            st.caption(f"正在編輯原先以 {legacy} 儲存的備註；不會另建一筆。")

    key = prefix + item + ":"
    payload = {"p_kind": kind, "p_item": item}
    if not st.session_state.get(key + "loaded"):
        try:
            row = probed[item] if item in probed else _read_note(account, kind, item)
            values = EMPTY_NOTE if row is None else row
        except (ServiceReadError, ValueError):
            st.warning("暫時無法讀取這筆備註，未變更已存資料。")
            return
        for field, value in values.items():
            st.session_state[key + field] = float(value) if isinstance(value, (int, Decimal)) else value
        st.session_state[key + "loaded"] = True
    with st.form(key + "edit"):
        note = st.text_area(f"備註／研究理由（最多 {MAX_NOTE_LENGTH:,} 字）", key=key + "note",
                            help="超過上限時會保留草稿並拒絕儲存，不會截斷或覆蓋已儲存的備註。")
        values = {}
        if kind == "watch":
            for field, label in (("target", "目標價"), ("grid_low", "網格下限"), ("grid_high", "網格上限")):
                values[field] = st.number_input(label + "（選填，標的報價幣別）", value=None,
                                                max_value=1e9, step=0.0001, format="%.4f", key=key + field)
        else:
            values = dict(target=None, grid_low=None, grid_high=None)
        submitted = st.form_submit_button("儲存備註")
    if not submitted:
        return
    try:
        cleaned = validated_note(note, **values)
    except ValueError as error:
        st.error(str(error))
        return
    try:
        receipt = request_simulation_rpc(account, "gvi_save_account_research_note",
                                         {**payload, **{f"p_{field}": value for field, value in cleaned.items()}})
        if receipt != {"saved": True}:
            raise ServiceReadError()
    except (ValueError, ServiceReadError):
        st.warning("未確認是否已儲存；請重新載入核對。")
    else:
        st.session_state.pop(resolution_key, None)
        st.success("備註已儲存。" if any(cleaned.values()) else "備註已清除。")
