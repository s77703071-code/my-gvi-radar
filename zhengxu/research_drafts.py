"""Explicitly saved, private planning drafts. Not research evidence or a trade order."""

import re
from uuid import UUID, uuid4

import streamlit as st

from .foundation import AccountScope, ServiceReadError, feature_enabled
from .research_journal import research_table_request

FEATURE = "GVI_RESEARCH_DRAFTS"
TABLE = "gvi_research_drafts"
COLUMNS = "user_id,draft_id,title,symbol,note,revision"
PAGE_SIZE = 30


def _owner(account):
    if feature_enabled(FEATURE):
        try:
            account_scope = AccountScope.from_session(account)
            if account_scope.cloud_id is not None:
                return account_scope
        except ValueError:
            pass
    raise ServiceReadError(403)


def _fields(title, symbol, note):
    title, symbol, note = title.strip(), symbol.strip().upper(), note.strip()
    if not 1 <= len(title) <= 80 or len(note) > 2000:
        raise ValueError("標題需為 1～80 字，備註最多 2,000 字；超過上限不會截斷。")
    if not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^=-]{0,23}", symbol):
        raise ValueError("請輸入有效的研究代碼，例如 2603.TW 或 AAPL。")
    if any("\x00" in field for field in (title, note)):
        raise ValueError("草稿含無法保存的字元。")
    return dict(title=title, symbol=symbol, note=note)


def _request(account, method, *, draft_id=None, revision=None, page=0, payload=None):
    scope = _owner(account)
    params = {"user_id": f"eq.{scope.cloud_id}", "select": COLUMNS}
    if draft_id is not None and method != "POST":
        params.update(draft_id=f"eq.{UUID(draft_id)}", revision=f"eq.{revision}")
    if method == "GET":
        params.update(order="draft_id.asc", limit=PAGE_SIZE + 1, offset=page * PAGE_SIZE)
    elif method == "POST":
        # An insert filter cannot enforce ownership. RLS compares this claimed
        # scope against the validated token, rejecting mismatched sessions.
        params.pop("user_id")
        payload = {**payload, "user_id": str(scope.cloud_id)}
    resp = research_table_request(account, TABLE, method, params=params, payload=payload,
                                  representation=method != "GET")
    if resp.status_code != (201 if method == "POST" else 200):
        raise ServiceReadError(resp.status_code)
    try:
        rows = resp.json()
        if not isinstance(rows, list):
            raise ValueError()
        for row in rows:
            if (row["user_id"] != str(scope.cloud_id) or str(UUID(row["draft_id"])) != row["draft_id"]
                    or type(row["revision"]) is not int or row["revision"] < 1):
                raise ValueError()
            if any(not isinstance(row[field], str) for field in ("title", "symbol", "note")):
                raise ValueError()
    except (AttributeError, ValueError, KeyError, TypeError) as error:
        raise ServiceReadError() from error
    if method != "GET":
        if not rows and method in {"PATCH", "DELETE"}:
            raise ValueError("草稿已由其他視窗變更或刪除。本次未寫入，請重新選取草稿。")
        expected_revision = 1 if method == "POST" else revision + (method == "PATCH")
        if len(rows) != 1 or rows[0]["draft_id"] != draft_id or rows[0]["revision"] != expected_revision:
            raise ServiceReadError()
    elif len(rows) > PAGE_SIZE + 1:
        raise ServiceReadError()
    return rows


def _editor(account, key, panel_key, row=None):
    if row is not None:
        draft_id = row["draft_id"]
    else:
        generated_id = key + ":pending_id"
        draft_id = st.session_state.get(generated_id)
        if draft_id is None:
            draft_id = st.session_state[generated_id] = str(uuid4())
    with st.form(key):
        title = st.text_input("研究標題（最多 80 字）", value=row["title"] if row else "")
        symbol = st.text_input("研究代碼", value=row["symbol"] if row else "",
                               help="請使用完整市場代碼，例如 3293.TWO。")
        note = st.text_area("研究假設與筆記（最多 2,000 字）", value=row["note"] if row else "")
        submitted = st.form_submit_button("更新草稿" if row else "新增草稿")
    if submitted:
        try:
            values = _fields(title, symbol, note)
            if row:
                revision = row["revision"]
                _request(account, "PATCH", draft_id=draft_id, revision=revision,
                         payload=values)
            else:
                _request(account, "POST", draft_id=draft_id, payload={"draft_id": draft_id, **values})
        except ValueError as error:
            st.warning(str(error))
        except ServiceReadError:
            st.warning("未確認是否已儲存。繼續操作前請重新載入核對，避免重複新增。")
        else:
            st.session_state[panel_key + ":notice"] = "草稿已更新。" if row else "草稿已新增。"
            if row is None:
                st.session_state.pop(generated_id, None)
                st.session_state[panel_key + ":generation"] = uuid4().hex
            st.rerun()


def render_research_drafts(account):
    try:
        scope = _owner(account)
    except ServiceReadError:
        return
    key = f"workbench_research_drafts:{scope.local_id}:{scope.cloud_id}"
    st.caption("私人草稿不會執行研究、呼叫 AI、更新投資組合或寫入研究日誌。")
    if notice := st.session_state.pop(key + ":notice", None):
        st.success(notice)
    page = st.number_input("草稿頁次", min_value=1, max_value=10000, step=1, key=key + ":page")
    try:
        rows = _request(account, "GET", page=page - 1)
    except ServiceReadError:
        st.warning("暫時無法讀取私人草稿，未開放編輯。請確認登入狀態後重試。")
        return
    if len(rows) > PAGE_SIZE:
        st.caption("還有下一頁草稿。")
    by_id = {row["draft_id"]: row for row in rows[:PAGE_SIZE]}
    selected = st.selectbox("選擇草稿", [None, *by_id], key=key + ":selected",
                            format_func=lambda item: "建立新草稿" if item is None else
                            f"{by_id[item]['symbol']}｜{by_id[item]['title']} · {item[:8]}")
    if selected is None:
        generation = st.session_state.get(key + ":generation", "initial")
        _editor(account, key + ":new-" + generation, key)
        return
    row = by_id.get(selected)
    if row is None:
        return
    edit_key = f"{key}:{selected}/{row['revision']}"
    _editor(account, edit_key, key, row)
    with st.form(edit_key + ":remove"):
        confirmed = st.checkbox("確認刪除這筆草稿（不會影響日誌或帳本）")
        remove = st.form_submit_button("刪除草稿")
    if remove and confirmed:
        try:
            _request(account, "DELETE", draft_id=selected, revision=row["revision"])
        except ValueError as error:
            st.warning(str(error))
        except ServiceReadError:
            st.warning("未確認是否已刪除。請重新載入核對。")
        else:
            st.session_state[key + ":notice"] = "草稿已刪除。"
            st.rerun()
    elif remove:
        st.warning("請先勾選確認，草稿未刪除。")
