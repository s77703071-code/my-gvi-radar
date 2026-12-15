"""Read-only display helpers for wide research results and official trade dates."""

from datetime import date, datetime
import re

import pandas as pd
import streamlit as st


COMPACT_RESULTS = "重點卡片"
FULL_RESULTS = "完整表格"


def display_iso_date(value):
    """Render a daily value without changing the authoritative data or its time zone."""
    if value is None or pd.isna(value):
        return "待核對"
    if isinstance(value, date):
        return (value.date() if isinstance(value, datetime) else value).isoformat()
    raw = str(value).strip()
    if not raw:
        return "待核對"
    numeric = re.fullmatch(r"(\d{3,4})(\d{2})(\d{2})", raw)
    separated = re.fullmatch(r"(?:民國\s*)?(\d{2,4})[年/.-](\d{1,2})[月/.-](\d{1,2})日?", raw)
    matched = numeric or separated
    try:
        if matched:
            year_text, month, day = matched.groups()
            year = int(year_text) + (1911 if len(year_text) < 4 else 0)
            return date(year, int(month), int(day)).isoformat()
        if re.match(r"^\d{4}-\d{2}-\d{2}[T ]", raw):
            return datetime.fromisoformat(raw).date().isoformat()
    except ValueError:
        pass
    return f"待核對（原始值：{raw}）"


def with_display_dates(frame, fields):
    result = frame.copy()
    for field in fields:
        if field in result:
            result[field] = result[field].map(display_iso_date)
    return result


def _display_value(value):
    return "—" if value is None or pd.isna(value) or str(value).strip() == "" else str(value)


def render_record_detail(row, primary, *, omit=()):
    """Show key fields without horizontal scrolling; keep all remaining fields accessible."""
    with st.container(border=True):
        for field in primary:
            if field in row:
                st.text(f"{field}：{_display_value(row[field])}", width="stretch", wrap=True)
        secondary = tuple(field for field in row if field not in (*primary, *omit))
        if secondary:
            with st.expander("查看其餘欄位"):
                for field in secondary:
                    st.text(f"{field}：{_display_value(row[field])}", width="stretch", wrap=True)


def choose_compact_result(frame, *, primary, title_fields, key, label, position=False):
    """Pick and inspect a result using a narrow, native control."""
    if frame.empty:
        st.caption("本組沒有可顯示的項目。")
        return None
    records = frame.reset_index(drop=True).to_dict("records")

    def label_for(i):
        row = records[i]
        parts = [_display_value(row[field]) for field in title_fields if field in row]
        if position:
            parts.insert(0, f"第 {i + 1} 名")
        return " · ".join(parts)

    selected = st.selectbox(label, tuple(range(len(records))), format_func=label_for, key=key, width="stretch")
    if selected is not None:
        render_record_detail(records[selected], primary)
    return selected


def choose_table_result(frame, *, key, pin=None):
    config = {pin: st.column_config.TextColumn(pinned=True)} if pin and pin in frame else None
    table = st.dataframe(frame, hide_index=True, width="stretch", column_config=config, key=key,
                         on_select="rerun", selection_mode="single-row")
    selected = list(table.selection.rows)
    if selected and 0 <= selected[0] < len(frame):
        return selected[0]
    return None
