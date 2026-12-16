"""Private research notes; kept separate from prices, transactions and positions."""
from decimal import Decimal
from math import isfinite

import streamlit as st

from .foundation import AccountScope, ServiceReadError, feature_enabled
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
    key = prefix + item + ":"
    if st.button("重新載入備註", key=key + "reload"):
        for field in (*EMPTY_NOTE, "loaded"):
            st.session_state.pop(key + field, None)
    payload = {"p_kind": kind, "p_item": item}
    if not st.session_state.get(key + "loaded"):
        try:
            row = request_simulation_rpc(account, "gvi_read_account_research_note", payload)
            if row is not None and (not isinstance(row, dict) or row.keys() != EMPTY_NOTE.keys()):
                raise ValueError("備註格式無法核對。")
            values = EMPTY_NOTE if row is None else validated_note(**row)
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
        st.success("備註已儲存。" if any(cleaned.values()) else "備註已清除。")
