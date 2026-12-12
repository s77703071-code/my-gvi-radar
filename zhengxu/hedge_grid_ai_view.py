"""Show plain and technical readings of the same verified hedge-grid findings."""

import streamlit as st

from .foundation import feature_enabled
from .gemini_research_view import DEFAULT_MODEL, MODEL_NAME
from .hedge_grid_ai import AI_VERSION, SECTION_LABELS, hedge_grid_observations, request_hedge_grid_review


PROVIDER = "hedge-grid-gemini"


def _read_model_config():
    try:
        return (str(st.secrets.get("GEMINI_API_KEY","")).strip(),
                str(st.secrets.get("GVI_RESEARCH_GEMINI_MODEL",DEFAULT_MODEL)).strip())
    except (KeyError,FileNotFoundError):
        return "", DEFAULT_MODEL


def show_hedge_grid_review_priority(analysis):
    ordering = analysis.get("priority")
    model = analysis.get("model")
    if (analysis.get("version") != AI_VERSION or not isinstance(ordering,list) or len(ordering) != len(SECTION_LABELS)
            or any(not isinstance(key,str) for key in ordering) or set(ordering) != set(SECTION_LABELS)
            or not isinstance(model,str) or not MODEL_NAME.fullmatch(model)):
        st.caption("保存的對沖網格解讀格式無法辨識。")
        return
    st.caption(f"Gemini · {model} · 對沖網格解讀次序")
    st.write(" → ".join(SECTION_LABELS[key] for key in ordering))


def render_hedge_grid_ai(archive, state, *, widget_key):
    observations = hedge_grid_observations(archive)
    digest = archive["input_digest"]
    if state.get("input_digest") != digest:
        state.clear()
        state["input_digest"] = digest
    with st.expander("AI 智慧分析與研究解說"):
        style = st.radio("解說方式",("一般白話","專業"),horizontal=True,key=f"{widget_key}_style")
        if feature_enabled("GVI_HEDGE_GRID_AI"):
            st.caption("Gemini 可重新排列已核對的研究重點。送出內容只含分類與比較方向。")
            if st.button("請 Gemini 排列對沖研究重點",key=f"{widget_key}_generate"):
                key, model = _read_model_config()
                if not key or not MODEL_NAME.fullmatch(model):
                    st.info("目前沒有可用的 Gemini 設定，仍可查看以下研究解說。")
                else:
                    try:
                        ordering = request_hedge_grid_review(observations,key,model)
                    except (ValueError,TypeError,RecursionError):
                        st.warning("Gemini 回覆無法和本次證據核對。")
                    except Exception:
                        st.warning("Gemini 暫時無法完成，可繼續查看已核對的研究解說。")
                    else:
                        state["analysis"] = {"provider":PROVIDER,"model":model,"version":AI_VERSION,
                                             "input_digest":digest,"priority":list(ordering)}
        analysis = state.get("analysis") if feature_enabled("GVI_HEDGE_GRID_AI") else None
        if analysis:
            show_hedge_grid_review_priority(analysis)
        for item in analysis["priority"] if analysis else observations:
            observation = observations[item]
            st.markdown(f"**{SECTION_LABELS[item]}**")
            st.write(observation.plain if style == "一般白話" else observation.technical)
    return analysis
