"""Exchange a public research task with the user's own model through files."""

import json
from pathlib import Path

import streamlit as st

from local_ai_runner import CHECKS, MAX_PACKET, MODEL_ID, PROVIDERS, make_task, packet_bytes, validate_result

from .quote_contract import QuoteKind, QuoteStatus


def research_task(run):
    quote = run.quote
    if run.demo or quote is None or quote.kind is not QuoteKind.CHART_BAR or quote.status is QuoteStatus.UNAVAILABLE:
        raise ValueError("目前沒有可送交本機的公開日線。")
    return make_task(run.run_id,{"symbol":quote.symbol,"day":quote.as_of.isoformat(),"price":str(quote.price),
                                 "source":quote.source,"currency":quote.currency or "未驗證","status":quote.status.value})


def show_imported_analysis(analysis, *, labels=PROVIDERS, context="本機匯入，待覆核"):
    provider = analysis.get("provider")
    checks = analysis.get("checks")
    model = analysis.get("model")
    if (not isinstance(provider,str) or provider not in labels
            or not isinstance(model,str) or not MODEL_ID.fullmatch(model)
            or not isinstance(checks,list) or not 2<=len(checks)<=3
            or not all(isinstance(value,str) and value in CHECKS for value in checks)):
        st.caption("保存的解讀格式無法辨識。")
        return
    st.caption(f"{labels[provider]} · {model} · {context}")
    for index,key in enumerate(checks,1):
        st.text(f"{index}. {CHECKS[key]}")


def render_local_research(run, results):
    task = research_task(run)
    key = f"workbench_local_model_{run.run_id}"
    with st.expander("本機 AI 研究"):
        st.caption("下載公開日線任務，在自己的電腦執行，再匯入結果。持倉、資金與日誌留在平台內。")
        cols = st.columns(2)
        filename = f"zhengxu-research-{run.run_id[:8]}.json"
        cols[0].download_button("下載研究任務", packet_bytes(task), file_name=filename,
                                mime="application/json", key=f"{key}_task")
        runner = Path(__file__).resolve().parents[1] / "local_ai_runner.py"
        cols[1].download_button("下載本機執行工具", runner.read_bytes(), file_name=runner.name,
                                mime="text/x-python", key=f"{key}_runner")
        provider = st.selectbox("本機模型服務", tuple(PROVIDERS), format_func=PROVIDERS.get, key=f"{key}_provider")
        st.code(f'python local_ai_runner.py {filename} --provider {provider} --model "模型名稱"',language="text")
        st.caption("使用已安裝在本機的模型。Ollama 請開啟本機模式，LM Studio 請啟動本機伺服器。")
        uploaded = st.file_uploader("匯入本機研究結果 JSON", type=["json"], key=f"{key}_file")
        if uploaded and st.button("核對並附加結果", key=f"{key}_accept"):
            try:
                if uploaded.size>MAX_PACKET:
                    raise ValueError("結果檔超出處理上限。")
                results[run.run_id] = validate_result(json.loads(uploaded.getvalue()),task)
            except (ValueError, UnicodeError, RecursionError):
                st.warning("結果檔無法核對。請使用這次研究任務的完整回傳。")
        if run.run_id in results:
            show_imported_analysis(results[run.run_id])
