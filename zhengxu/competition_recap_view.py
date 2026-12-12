"""Compare opt-in competition reviews on the participant's own evidence."""

import re

import streamlit as st

from .competition_recap import RECOMMENDATIONS, VERSION, generate_recap, prepare_recap
from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .research_ai import generate_content_with_retry
from .simulation_api import request_simulation_rpc


STATE = "workbench_contest_recap"
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")


def _platform_model():
    try:
        return (str(st.secrets.get("GEMINI_API_KEY","")).strip(),
                str(st.secrets.get("GVI_COMPETITION_RECAP_MODEL","gemini-3.8-flash")).strip())
    except (FileNotFoundError,KeyError):
        return "",""


def render_competition_recap(account, event):
    owner = AccountScope.from_session(account)
    state = st.session_state.get(STATE)
    if not state or state["owner"] != owner:
        for key in list(st.session_state.keys()):
            if key.startswith("workbench_recap_"):
                st.session_state.pop(key,None)
        state = {"owner":owner,"reports":{}}
        st.session_state[STATE] = state
    with st.expander("賽後 AI 檢討"):
        try:
            procedure = ("gvi_competition_short_recap_evidence" if feature_enabled("GVI_COMPETITION_SHORT_RECAP")
                         else "gvi_competition_recap_evidence")
            evidence = request_simulation_rpc(account,procedure,{"p_event":event["id"]})
            inputs = prepare_recap(evidence)
        except (KeyError,TypeError,ValueError,ServiceReadError,RuntimeError) as error:
            st.warning(failure_message(error,"目前無法讀取個人賽後證據。"))
            return
        st.caption(f"賽規 {evidence['rule_version']} · 結算 {evidence['settled_at']} · 檢討版本 {VERSION}")
        st.dataframe([{"檢討面向":label,"可核對內容":value} for label,value in inputs.facts],hide_index=True)
        st.caption("按下產生後，會將自己的比例績效、交易次數及 AI 執行摘要提供給選定的 Gemini 模型。")
        prefix = f"workbench_recap_{event['id']}"
        mode = st.radio("檢討來源",("平台指定 Gemini","自備 Gemini"),horizontal=True,key=prefix+"_provider")
        if mode=="平台指定 Gemini":
            key, model = _platform_model()
        else:
            key = st.text_input("自備 Gemini API Key",type="password",key=prefix+"_key").strip()
            model = st.text_input("自備模型識別",key=prefix+"_model").strip()
        outputs = state["reports"].setdefault((event["id"],evidence["settled_at"]),{})
        if st.button("依結算證據產生檢討",key=prefix+"_generate"):
            if not key or not MODEL_NAME.fullmatch(model):
                st.info("請核對 Gemini 金鑰和模型識別。")
            else:
                try:
                    result = generate_recap(inputs,lambda prompt,schema: generate_content_with_retry(
                        prompt,key,response_schema=schema,model_name=model,
                    ))
                except ValueError:
                    st.warning("模型回覆缺少可核對的檢討方向。上方結算證據仍可查看。")
                except Exception:
                    st.warning("Gemini 暫時無法產生檢討。上方結算證據仍可查看。")
                else:
                    outputs[mode] = (model,result)
        if outputs:
            columns = st.columns(len(outputs))
            for column,(provider,(model,reviews)) in zip(columns,outputs.items(),strict=True):
                with column:
                    st.markdown(f"##### {provider}")
                    st.caption(model)
                    for key in reviews:
                        st.write(RECOMMENDATIONS[key])
