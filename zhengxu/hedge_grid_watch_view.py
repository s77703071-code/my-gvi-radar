"""Manage member-owned background hedge grid checks."""

from datetime import date
import re
from uuid import UUID

import streamlit as st

from .asset_state import ledger_number
from .foundation import Failure, ServiceReadError, failure_message
from .hedge_grid_evidence import verify_hedge_grid_archive
from .research_strategy_evidence import json_bytes
from .simulation_api import request_simulation_rpc


STATUSES = {"waiting":"待首次巡檢","updated":"已核對新收盤資料","no_new_session":"目前沒有新收盤",
            "data_unavailable":"暫缺可核對資料","revised_history":"原期間的行情或事件有修訂",
            "limit_reached":"已達可續查的期間或存檔上限"}


def render_hedge_grid_watch(account, run_id, symbol):
    try:
        data = request_simulation_rpc(account,"gvi_read_hedge_grid_watch",{"p_run":run_id})
        if not isinstance(data,dict) or type(data.get("available")) is not bool:
            raise ServiceReadError()
        watch = data.get("watch")
        if watch is not None and (not isinstance(watch,dict) or watch.get("status") not in STATUSES):
            raise ServiceReadError()
    except (RuntimeError,ServiceReadError,ValueError) as error:
        st.warning(failure_message(error,"暫時無法讀取對沖風險巡檢。"))
        return
    if not data["available"] and watch is None:
        return
    key = f"workbench_hedge_grid_watch_{run_id}"
    if watch:
        st.caption(f"{STATUSES[watch['status']]} · 最近巡檢 {watch.get('checked_at') or '尚未執行'}")
    else:
        st.caption("背景巡檢使用新收盤的公開日線，依本次研究門檻在站內提醒反向相關性轉弱。")
    if st.button("停止背景風險巡檢" if watch else "開啟背景風險巡檢",key=f"{key}_toggle"):
        try:
            enabled = request_simulation_rpc(account,"gvi_set_hedge_grid_watch",{"p_run":run_id,"p_active":watch is None})
            if enabled is not (watch is None):
                raise ServiceReadError()
        except ValueError as error:
            st.warning(str(error))
        except (RuntimeError,ServiceReadError) as error:
            st.warning(failure_message(error,"暫時無法變更對沖巡檢。"))
        else:
            st.rerun()
    if watch and isinstance(watch.get("latest"),dict) and st.toggle("查閱巡檢證據",key=f"{key}_latest"):
        latest = watch["latest"]
        try:
            valid = verify_hedge_grid_archive(latest,symbol)
        except (ValueError,KeyError,TypeError,ArithmeticError):
            valid = False
        if not valid:
            st.warning("重跑未能核對最近巡檢結果。")
            return
        st.caption(f"最近核對日 {latest['input']['dates'][-1]} · 快照 {latest['input_digest'][:12]}")
        mode = latest["input"]["hedge_plan"]["mode"]
        risk = latest["result"]["risk_history"]["strategies"]["hedge_"+mode]["latest"]
        columns = st.columns(3)
        correlation = risk["correlation"]
        columns[0].metric("決策時相關性",f"{float.fromhex(correlation):.3f}" if correlation else "資料不足")
        columns[1].metric("對沖回撤",f"{float.fromhex(risk['hedged_drawdown']):.2%}")
        columns[2].metric("同組未對沖回撤",f"{float.fromhex(risk['unhedged_drawdown']):.2%}")
        st.download_button("下載背景巡檢證據 JSON",json_bytes(latest),
                           file_name=f"hedge-grid-watch-{latest['input_digest'][:12]}.json",
                           mime="application/json",key=f"{key}_download")


def hedge_watch_alert_run(account,event_key):
    prefix, _, identifier = event_key.partition(":")
    if prefix!="hedge_grid_watch":
        raise ValueError("對沖通知格式無法辨識。")
    result = request_simulation_rpc(account,"gvi_hedge_grid_watch_alert",{"p_alert":str(UUID(identifier))})
    return str(UUID(result)) if result else None


def render_hedge_watch_alert(account,event_key):
    prefix, _, identifier = event_key.partition(":")
    if prefix!="hedge_grid_watch":
        raise ValueError("對沖通知格式無法辨識。")
    identifier = str(UUID(identifier))
    try:
        alert = request_simulation_rpc(account,"gvi_hedge_grid_watch_alert_evidence",{"p_alert":identifier})
    except ServiceReadError as error:
        if error.reason is Failure.UNAVAILABLE:
            return hedge_watch_alert_run(account,event_key)
        raise
    if alert is None:
        return None
    if (not isinstance(alert,dict) or alert.get("alert_id")!=identifier
            or not re.fullmatch(r"[0-9a-f]{64}",alert.get("input_digest") or "")):
        raise ServiceReadError()
    run = str(UUID(alert.get("run_id")))
    trading_day = date.fromisoformat(alert.get("trading_day"))
    evidence = alert.get("evidence")
    if evidence is None:
        st.caption(f"{trading_day} 的舊巡檢通知 · 快照 {alert['input_digest'][:12]}。")
        return run
    if not isinstance(evidence,dict) or not re.fullmatch(r"[0-9a-f]{64}",evidence.get("risk_digest") or ""):
        raise ServiceReadError()
    prior, current, threshold = (ledger_number(evidence.get(key))
                                 for key in ("previous_correlation","correlation","threshold"))
    decision_day = date.fromisoformat(evidence.get("decision_day"))
    if prior is None or current is None or threshold is None or decision_day>=trading_day:
        raise ServiceReadError()
    st.caption(f"研究交易日 {trading_day} · 作為決策依據的收盤日 {decision_day}。")
    st.write(f"反向相關係數由 {prior:.3f} 變為 {current:.3f}，原研究門檻 {threshold:.3f}。")
    st.caption(f"通知所用研究快照 {alert['input_digest'][:12]} · 風險序列 {evidence['risk_digest'][:12]}。")
    st.download_button("下載此筆對沖通知證據 JSON",json_bytes(alert),
                       file_name=f"hedge-grid-alert-{identifier[:8]}.json",mime="application/json",
                       key=f"hedge-grid-alert-{identifier}")
    return run
