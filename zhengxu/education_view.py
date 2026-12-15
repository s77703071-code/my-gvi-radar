"""Read published lessons, save versioned progress and run optional public-content tutoring."""

from uuid import uuid4

import streamlit as st

from .discipline_view import render_discipline

from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .module_registry import HISTORICAL_REPLAY, MODULE_GROUPS, module_display_name
from .research_ai import generate_content_with_retry
from .research_workflow_view import _gemini_key
from .simulation_api import request_simulation_rpc
from .workbench import _open_workbench_module


STATE_KEY = "workbench_education"
SECTIONS = {
    "purpose": "功能用途", "steps": "操作方式", "measure": "參數與指標", "calculation": "計算原理",
    "read": "判讀方式", "when": "適用環境", "common": "常見錯誤", "risk": "風險與限制",
    "case": "教學案例",
}
TUTOR_ACTIONS = ("用白話解釋本課", "拆解計算步驟", "說明案例與使用限制")


def _answer(account, state, lesson_id):
    payload = state["pending"][lesson_id]
    try:
        result = request_simulation_rpc(account, "gvi_answer_lesson", payload)
        if not isinstance(result, dict) or result.get("lesson_id") != lesson_id:
            raise ServiceReadError()
    except ValueError as error:
        state["pending"].pop(lesson_id)
        state["feedback"][lesson_id] = {"error": str(error)}
    except (ServiceReadError, RuntimeError) as error:
        state["feedback"][lesson_id] = {
            "error": failure_message(error, "目前無法確認答題結果。重試會使用原答題識別。"),
        }
    else:
        state["pending"].pop(lesson_id)
        state["feedback"][lesson_id] = result
    st.rerun()


def _quiz(account, state, lesson):
    lesson_id = lesson["id"]
    feedback = state["feedback"].get(lesson_id)
    if feedback:
        if "error" in feedback:
            st.warning(feedback["error"])
        elif feedback["correct"]:
            st.success(feedback["explanation"])
            if feedback["points_earned"]:
                st.caption(f"本次已取得 {feedback['points_earned']} 點。")
        else:
            st.info(feedback["explanation"])
    if lesson["opened_at"] is None:
        if st.button("開始本課", key=f"workbench_lesson_start_{lesson_id}"):
            try:
                if request_simulation_rpc(account, "gvi_start_lesson", {"p_lesson":lesson_id}) is not True:
                    raise ServiceReadError()
            except (ValueError, ServiceReadError, RuntimeError) as error:
                st.warning(failure_message(error, "目前無法保存開始狀態。"))
            else:
                st.rerun()
        return
    if lesson_id in state["pending"]:
        if st.button("重試相同答題", key=f"workbench_lesson_retry_{lesson_id}"):
            _answer(account, state, lesson_id)
        return
    with st.form(f"workbench_education_quiz_{lesson_id}"):
        choice = st.radio(lesson["prompt"], range(len(lesson["choices"])), index=None,
                          format_func=lambda index: lesson["choices"][index])
        sent = st.form_submit_button("送出答題")
    if sent:
        if choice is None:
            st.warning("請選擇一項答案。")
        else:
            state["pending"][lesson_id] = {"p_lesson":lesson_id,"p_operation":str(uuid4()),"p_answer":choice}
            _answer(account, state, lesson_id)


def public_teaching_prompt(lesson, goal):
    material = "\n".join(f"{label} {lesson['content'][key]}" for key, label in SECTIONS.items())
    return ("你是正序的投資教育助教。僅使用下面已發布課程與教學案例，不補造市場數據，"
            "不可提供個人化買賣指令或宣稱獲利。若內容不足請指出。"
            f"任務 {goal}。課程 {lesson['title']}，版本 {lesson['version']}。\n{material}")


def _practice(state, lesson):
    module = lesson.get("module_link")
    if module in MODULE_GROUPS or (module == HISTORICAL_REPLAY and feature_enabled("GVI_HISTORICAL_REPLAY")):
        st.button(f"前往練習 · {module_display_name(module)}", on_click=_open_workbench_module, args=(module,), width="stretch")
    if not feature_enabled("GVI_EDUCATION_AI"):
        return
    lesson_id = lesson["id"]
    task = st.selectbox("AI 教學方式", TUTOR_ACTIONS, key=f"workbench_tutor_goal_{lesson_id}")
    if st.button("請 Gemini 解說本課", key=f"workbench_tutor_run_{lesson_id}"):
        key = _gemini_key()
        if not key:
            st.info("目前沒有設定 Gemini。你仍可閱讀原課程及案例。")
        else:
            try:
                answer = generate_content_with_retry(public_teaching_prompt(lesson, task), key)
                if not isinstance(answer, str) or not answer.strip():
                    raise ValueError("Empty response")
            except Exception:
                st.warning("Gemini 暫時無法解說。原課程內容仍可閱讀。")
            else:
                state["tutor"][lesson_id] = answer
    if lesson_id in state["tutor"]:
        st.caption("AI 輔助解說，請核對上方課程與公式。")
        st.text(state["tutor"][lesson_id])


def _manage_reward(account, lesson):
    if not feature_enabled("GVI_EDUCATION_ADMIN"):
        return
    try:
        if request_simulation_rpc(account, "gvi_can_publish_competition", {}) is not True:
            return
    except (ServiceReadError, RuntimeError):
        return
    with st.expander("管理課程獎勵"):
        if lesson.get("reward_configured"):
            st.caption("本版已有核准的點數規則。")
            return
        with st.form(f"workbench_education_reward_{lesson['id']}"):
            values, duration = st.columns(2)
            points = values.number_input("完成點數", min_value=1, value=None, step=1)
            expires = duration.number_input("有效天數（選填）", min_value=1, value=None, step=1)
            version = st.text_input("獎勵規則版本", max_chars=80)
            st.caption("規則只適用設定後首次完成者。")
            approved = st.form_submit_button("確認啟用獎勵")
        if approved:
            if points is None or not version.strip():
                st.warning("請設定完成點數與規則版本。")
                return
            try:
                result = request_simulation_rpc(account, "gvi_set_lesson_reward", {
                    "p_lesson": lesson["id"], "p_points": points, "p_expiry": expires, "p_version": version.strip(),
                })
                if result is not True:
                    raise ServiceReadError()
            except (ValueError, ServiceReadError, RuntimeError) as error:
                st.warning(failure_message(error, "目前無法核對課程獎勵設定。"))
            else:
                st.rerun()


def render_education(account):
    st.title("投資教育")
    render_discipline("education")
    owner = AccountScope.from_session(account)
    state = st.session_state.get(STATE_KEY)
    if state is None or state["owner"] != owner:
        state = {"owner":owner,"feedback":{},"pending":{},"tutor":{}}
        st.session_state[STATE_KEY] = state
    try:
        catalog = request_simulation_rpc(account, "gvi_education_catalog", {})
        if not isinstance(catalog, list) or any(not isinstance(lesson, dict) for lesson in catalog):
            raise ServiceReadError()
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法讀取投資教育。"))
        return
    if not catalog:
        st.info("目前沒有已發布課程。")
        return
    completed = sum(lesson["completed_at"] is not None for lesson in catalog)
    st.progress(completed / len(catalog), text=f"已完成 {completed}／{len(catalog)} 課")
    lessons = {lesson["id"]: lesson for lesson in catalog}
    selected = st.selectbox("課程", tuple(lessons), key="workbench_education_course",
                            format_func=lambda item: lessons[item]["title"])
    lesson = lessons[selected]
    st.caption(f"課程版本 {lesson['version']}" + (" · 已完成" if lesson["completed_at"] else ""))
    if lesson.get("reward_configured"):
        if lesson["reward_claimed"]:
            st.caption("已領取本課獎勵。")
        elif lesson["completed_at"] is None:
            st.caption(f"首次完成可得 {lesson['reward_points']} 點。")
    _manage_reward(account, lesson)
    learn, question, practice = st.tabs(("課程內容", "自我檢查", "操作練習"))
    with learn:
        for key, title in SECTIONS.items():
            with st.expander(title, expanded=key in ("purpose","steps")):
                st.text(lesson["content"][key])
    with question:
        _quiz(account, state, lesson)
    with practice:
        _practice(state, lesson)
