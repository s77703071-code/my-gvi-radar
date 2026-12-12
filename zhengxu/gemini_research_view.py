"""Run one public-quote review with the selected Gemini credentials."""

import json
import re

import streamlit as st

from local_ai_runner import CHECKS, MAX_PACKET, OUTPUT_SCHEMA, packet_bytes, validate_checks

from .local_research_view import research_task, show_imported_analysis
from .research_ai import generate_content_with_retry


GEMINI_MODES = {"gemini-platform":"平台 Gemini", "gemini-personal":"個人 Gemini"}
DEFAULT_MODEL = "gemini-3.8-flash"
MODEL_NAME = re.compile(r"gemini-[A-Za-z0-9._-]{1,65}")
SESSION_KEY = "workbench_research_gemini_key"
MODE_KEY = "workbench_research_gemini_mode"


def _clear_personal_key():
    st.session_state.pop(SESSION_KEY,None)


def _review(task, mode, model, key):
    prompt = ("依此公開日 K 行情排序二至三個待查證項目，只回傳 checks。\n"
              + "。".join(f"{item}={label}" for item,label in CHECKS.items())+"\n"
              + packet_bytes(task["quote"]).decode("utf-8"))
    response = generate_content_with_retry(prompt, key, response_schema=OUTPUT_SCHEMA, model_name=model,
                                           timeout_ms=25000, attempts=1, store_interaction=False)
    if not isinstance(response,str) or len(response.encode("utf-8"))>MAX_PACKET:
        raise ValueError("Unexpected evidence output")
    return {"version":task["version"],"run_id":task["run_id"],"task_digest":task["task_digest"],
            "provider":mode,"model":model,"checks":validate_checks(json.loads(response))}


def render_gemini_workflow(run, output, read_platform_key):
    task = research_task(run)
    with st.expander("Gemini 雲端解讀", expanded=True):
        mode = st.radio("Gemini 金鑰來源", tuple(GEMINI_MODES), format_func=GEMINI_MODES.get,
                        horizontal=True, key=MODE_KEY, on_change=_clear_personal_key)
        if mode=="gemini-platform":
            key = read_platform_key()
            try:
                model = str(st.secrets.get("GVI_RESEARCH_GEMINI_MODEL",DEFAULT_MODEL)).strip()
            except (FileNotFoundError,KeyError):
                model = DEFAULT_MODEL
        else:
            key = st.text_input("個人 Gemini API Key", type="password", max_chars=200, key=SESSION_KEY).strip()
            model = st.text_input("個人 Gemini 模型", value=DEFAULT_MODEL, max_chars=72,
                                  key="workbench_research_gemini_personal_model").strip()
            st.button("清除個人金鑰", key="workbench_research_gemini_clear", on_click=_clear_personal_key)
        st.caption("送出後只提供本次公開日 K 行情。")
        if st.button("請 Gemini 排列查證項目", key="workbench_research_scoped_gemini"):
            if not key or not MODEL_NAME.fullmatch(model):
                st.info("請核對所選來源的金鑰和 Gemini 模型名稱。")
            else:
                try:
                    output[mode] = _review(task,mode,model,key)
                except (ValueError,TypeError,RecursionError):
                    st.warning("Gemini 回覆格式無法核對。可繼續查看原始證據。")
                except Exception:
                    st.warning("所選 Gemini 來源暫時無法完成。可檢查設定或稍後重試。")
        if output:
            for column, item in zip(st.columns(len(output)), output.values(), strict=True):
                with column:
                    show_imported_analysis(item,labels=GEMINI_MODES,context="待覆核")
