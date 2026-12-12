"""In-platform announcements and scoped discussion boards."""

from datetime import datetime, timedelta
from uuid import uuid4

import streamlit as st

from .competition_admin_view import _local_datetime
from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .official_close import TAIPEI
from .simulation_api import request_simulation_rpc


STATE_KEY = "workbench_community"
POST_STATES = {"visible": "公開", "hidden": "隱藏", "withdrawn": "已撤回"}


def _state(account, event_id):
    owner = AccountScope.from_session(account)
    states = st.session_state.get(STATE_KEY)
    if states is None or states["owner"] != owner:
        states = {"owner":owner,"contexts":{}}
        st.session_state[STATE_KEY] = states
    return states["contexts"].setdefault(event_id, {"pending":None,"note":None})


def _send(account, state):
    procedure, payload = state["pending"]
    try:
        result = request_simulation_rpc(account, procedure, payload)
        if procedure == "gvi_community_post":
            confirmed = isinstance(result, dict) and isinstance(result.get("id"), str)
        elif procedure == "gvi_community_publish_notice":
            confirmed = result == payload["p_id"]
        elif procedure == "gvi_community_change_post":
            confirmed = result == payload["p_state"]
        else:
            confirmed = result is True
        if not confirmed:
            raise ServiceReadError()
    except ValueError as error:
        state.update(pending=None, note=("warning", str(error)))
    except (ServiceReadError, RuntimeError) as error:
        state["note"] = ("warning", failure_message(error, "目前無法確認操作結果。重試會保留原識別。"))
    else:
        state.update(pending=None,note=("success","已保存本次操作。"))
    st.rerun()


def _form_post(account, state, event_id, parent_id=None):
    with st.form(f"workbench_community_write_{event_id}_{parent_id}", clear_on_submit=True):
        title = st.text_input("標題", max_chars=160) if parent_id is None else None
        body = st.text_area("內容" if parent_id is None else "回覆內容", max_chars=4000)
        submitted = st.form_submit_button("發布討論" if parent_id is None else "送出回覆")
    if not submitted:
        return
    if not body.strip() or (parent_id is None and not title.strip()):
        st.warning("請填寫必要內容。")
        return
    state["pending"] = ("gvi_community_post", {"p_event":event_id,"p_parent":parent_id,
        "p_operation":str(uuid4()),"p_title":title,"p_body":body})
    _send(account, state)


def _post_controls(account, state, post, admin):
    modes = []
    if admin and post["state"] in ("visible","hidden"):
        modes.append("hidden" if post["state"] == "visible" else "visible")
    if post["mine"] and post["state"] != "withdrawn":
        modes.append("withdrawn")
    if not modes:
        return
    actions = {**POST_STATES,"withdrawn":"撤回"}
    with st.form(f"workbench_community_moderate_{post['id']}"):
        control, detail = st.columns(2)
        new_state = control.selectbox("內容操作", tuple(modes), index=None, format_func=actions.get)
        reason = detail.text_input("原因", max_chars=500)
        submitted = st.form_submit_button("確認內容操作")
    if submitted:
        if new_state is None or not reason.strip():
            st.warning("請選擇操作並填寫原因。")
            return
        state["pending"] = ("gvi_community_change_post",{"p_post":post["id"],"p_operation":str(uuid4()),
                                                       "p_state":new_state,"p_reason":reason})
        _send(account,state)


def _load_board(account, event_id, parent_id):
    result = request_simulation_rpc(account, "gvi_community_board", {"p_event":event_id,"p_parent":parent_id})
    if not isinstance(result,dict) or not isinstance(result.get("posts"),list):
        raise ServiceReadError()
    return result


def _render_board(account, state, event_id, can_post):
    try:
        board = _load_board(account, event_id, None)
    except (ValueError, ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error,"目前無法讀取此討論區。"))
        return
    if board["archived"]:
        st.info("本場討論區已按發布時的規則封存。")
        can_post = False
    posts = {post["id"]:post for post in board["posts"]}
    can_moderate = board.get("can_moderate",False) and feature_enabled("GVI_COMMUNITY_ADMIN")
    if posts:
        selected = st.selectbox("討論串", tuple(posts), key=f"workbench_community_thread_{event_id}",
                                format_func=lambda key: posts[key]["title"])
        post = posts[selected]
        st.caption(f"{post['author']} · {post['posted_at']} · {POST_STATES[post['state']]}")
        st.text(post["body"])
        _post_controls(account, state, post, can_moderate)
        try:
            replies = _load_board(account, event_id, selected)["posts"]
        except (ValueError, ServiceReadError, RuntimeError) as error:
            st.warning(failure_message(error,"目前無法讀取回覆。"))
        else:
            if replies:
                by_id = {reply["id"]: reply for reply in replies}
                active_reply = st.selectbox("回覆",tuple(by_id),key=f"workbench_community_replies_{selected}",
                    format_func=lambda key: f"{by_id[key]['author']} · {by_id[key]['posted_at']}")
                reply = by_id[active_reply]
                st.text(reply["body"])
                _post_controls(account,state,reply,can_moderate)
            if can_post and post["state"] == "visible":
                _form_post(account,state,event_id,selected)
    elif not board["archived"]:
        st.info("目前沒有討論串。")
    if can_post:
        with st.expander("新增討論串"):
            _form_post(account,state,event_id)


def _announcement_form(account,state,event_id):
    if not feature_enabled("GVI_COMMUNITY_ADMIN"):
        return
    try:
        if request_simulation_rpc(account,"gvi_can_publish_competition",{}) is not True:
            return
    except (ServiceReadError,RuntimeError):
        return
    with st.expander("發布公告"):
        maintenance = event_id is None and st.checkbox("系統維護公告",key="workbench_community_maintenance")
        today = datetime.now(TAIPEI).date()
        with st.form(f"workbench_community_notice_{event_id}"):
            left,right=st.columns(2)
            title=left.text_input("公告標題",max_chars=160)
            version=right.text_input("公告版本",max_chars=80)
            body=st.text_area("公告內文",max_chars=8000)
            if maintenance:
                start_column, end_column = st.columns(2)
                with start_column:
                    starts = _local_datetime("開始顯示（台北）",today + timedelta(days=1))
                with end_column:
                    expires = _local_datetime("停止顯示（台北）",today + timedelta(days=2))
            else:
                starts = None
                has_expiry=st.checkbox("設定公告到期時間")
                expiry=_local_datetime("公告到期",today + timedelta(days=7))
                expires = expiry if has_expiry else None
            publish=st.form_submit_button("確認發布公告")
        if publish:
            if not all(value.strip() for value in (title,version,body)):
                st.warning("請填寫標題、內容及版本。")
                return
            if maintenance and datetime.fromisoformat(expires) <= datetime.fromisoformat(starts):
                st.warning("停止顯示時間必須晚於開始。")
                return
            state["pending"]=("gvi_community_publish_notice",{"p_id":str(uuid4()),"p_event":event_id,
                "p_title":title,"p_body":body,"p_version":version,"p_expires":expires,
                "p_kind":"maintenance" if maintenance else "general","p_visible_from":starts})
            _send(account,state)


def _announcements(account,state,event_id):
    try:
        records=request_simulation_rpc(account,"gvi_community_announcements",{})
        if not isinstance(records,list):
            raise ServiceReadError()
    except (ServiceReadError,RuntimeError) as error:
        st.warning(failure_message(error,"目前無法讀取公告。"))
        return
    listed=[notice for notice in records if notice["event_id"] == event_id]
    if not listed:
        st.info("目前沒有公告。")
    for notice in listed:
        prefix = "系統維護 · " if notice.get("kind") == "maintenance" else ""
        with st.expander(prefix + notice["title"] + ("" if notice["read_at"] else " · 未讀")):
            st.caption(f"版本 {notice['rule_version']} · 發布於 {notice['published_at']}")
            st.text(notice["body"])
            if not notice["read_at"] and st.button("標為已讀",key=f"workbench_community_read_{notice['id']}"):
                state["pending"]=("gvi_community_mark_read",{"p_notice":notice["id"]})
                _send(account,state)
    _announcement_form(account,state,event_id)


def render_community(account,event_id=None,can_post=True):
    if event_id is None:
        st.title("公告與討論")
    else:
        st.subheader("本場公告與討論")
    state=_state(account,event_id)
    note=state.pop("note",None)
    if note:
        (st.success if note[0]=="success" else st.warning)(note[1])
    if state["pending"]:
        if st.button("重試相同操作",key=f"workbench_community_retry_{event_id}"):
            _send(account,state)
        return
    announcements,discussion=st.tabs(("公告","討論區"))
    with announcements:
        _announcements(account,state,event_id)
    with discussion:
        _render_board(account,state,event_id,can_post)
