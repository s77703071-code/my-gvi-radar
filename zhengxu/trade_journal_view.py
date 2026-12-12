"""Read original fills and attach separately timestamped decision notes."""

from uuid import uuid4

import streamlit as st

from .administration import _dual_grid_access_decision

from .discipline_view import render_discipline
from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .hedge_grid_trade_log import render_grid_fill_log
from .hedge_grid_view import STATE_KEY as GRID_STATE, STRATEGIES as GRID_NAMES, SavedHedgeComparison
from .replay_view import REPLAY_KEY, REPLAY_SOURCE_KEY
from .replay_journal_view import render_saved_replays
from .research_journal import read_research_journal
from .research_workflow_view import render_research_journal
from .simulation_api import request_simulation_rpc


VENUE_NAMES = {"real":"雲端真實成交","paper":"常駐模擬","competition":"競賽帳本",
               "replay":"歷史重播","research":"研究決策"}
SIDES = {"buy":"買進","sell":"賣出","short":"借券賣出","cover":"買回"}
ORIGINS = {"ai":"競賽 AI","risk_closeout":"賽事風控強制回補","manual":"人工"}
STATE = "workbench_trade_journal"


def _show_replay(scope):
    replay = st.session_state.get(REPLAY_KEY)
    if replay is None or replay.owner != scope:
        st.info("本次登入尚未開啟歷史重播。")
        return
    st.caption(f"{replay.symbol} · {st.session_state.get(REPLAY_SOURCE_KEY,'本次重播')} · {replay.currency}")
    if not replay.activity:
        st.info("目前無重播交易紀錄。")
        return
    st.dataframe([{"委託日":entry.order.submitted_on,"處理日":entry.processed_on,"方向":entry.order.side.value,
                   "數量":entry.order.quantity,"成交價":entry.price,"手續費":entry.fees,"稅費":entry.tax,
                   "原因":entry.order.reason,"處理結果":entry.rejection or "成交"} for entry in replay.activity],
                 hide_index=True)


def _show_grid_research(account, scope):
    allowed, message = _dual_grid_access_decision(account, required=True)
    if not allowed:
        st.session_state.pop(GRID_STATE,None)
        st.warning(message)
        return
    saved = st.session_state.get(GRID_STATE)
    if not isinstance(saved,SavedHedgeComparison) or saved.scope_key[0] != scope:
        st.info("本次登入尚未執行對沖網格研究。")
        return
    if saved.source_error:
        st.caption("顯示同條件上次核對成功的歷史研究成交。")
    render_grid_fill_log(saved.result,GRID_NAMES,saved.evidence.archive["input"],key="workbench_journal_grid_research")


def _send_note(account,state):
    try:
        saved = request_simulation_rpc(account,"gvi_trade_journal_add_note",state["pending"])
        if saved != state["pending"]["p_id"]:
            raise ServiceReadError()
    except ValueError:
        state.update(pending=None,note=("warning","請核對欄位、交易來源及所附研究紀錄。"))
    except (ServiceReadError,RuntimeError):
        state["note"] = ("warning","目前無法確認是否已保存。重試會沿用原識別。")
    else:
        state.update(pending=None,note=("success","已新增交易日誌。"))
    st.rerun()


def _render_notes(account, fields, state):
    try:
        rows = request_simulation_rpc(account,"gvi_trade_journal_notes",fields)
        if not isinstance(rows,list):
            raise ServiceReadError()
    except (ValueError,ServiceReadError,RuntimeError) as error:
        st.warning(failure_message(error,"目前無法讀取這筆交易的日誌。"))
        return
    for row in rows:
        with st.expander("使用者事後紀錄 · " + row["saved_at"],expanded=False):
            if row["strategy"]:
                st.caption(f"策略 {row['strategy']} · 版本 {row['strategy_version'] or '未填'}")
            st.text(row["decision"])
            if row["risk"]:
                st.text("風險紀錄 " + row["risk"])
            if row["review"]:
                st.text("交易後檢討 " + row["review"])
            if row["research_id"]:
                relation = "連結的研究早於成交" if row["research_relation"]=="before_fill" else "連結的研究為事後資料或當日時間未核對"
                st.caption(f"{relation} · {row['research_id']}")
    key = f"{fields['p_ledger']}_{fields['p_trade']}"
    studies = {}
    if feature_enabled("GVI_RESEARCH_JOURNAL") and st.checkbox("附上自己的研究日誌",key=f"workbench_attach_{key}"):
        try:
            studies = {row["run_id"]:row for row in read_research_journal(account)}
        except (ValueError,ServiceReadError,RuntimeError) as error:
            st.warning(failure_message(error,"目前無法讀取可附上的研究日誌。"))
    with st.form(f"workbench_trade_note_{key}"):
        left,right = st.columns(2)
        strategy = left.text_input("策略（選填）",max_chars=100)
        version = right.text_input("策略版本（選填）",max_chars=60)
        decision = st.text_area("操作原因或決策回顧",max_chars=1000)
        risk = st.text_input("風險紀錄（選填）",max_chars=1000)
        review = st.text_area("交易後檢討（選填）",max_chars=1500)
        research = st.selectbox("研究紀錄",tuple(studies),index=None,
            format_func=lambda key: f"{studies[key]['snapshot'].get('symbol','研究')} · {studies[key]['saved_at']}"
        ) if studies else None
        send = st.form_submit_button("新增事後日誌")
    if send:
        if not decision.strip():
            st.warning("請填寫操作原因或決策回顧。")
            return
        state["pending"] = {**fields,"p_id":str(uuid4()),"p_strategy":strategy,"p_version":version,
                            "p_risk":risk,"p_decision":decision,"p_review":review,"p_research":research}
        _send_note(account,state)


def render_trade_journal(account):
    st.title("交易與研究日誌")
    scope = AccountScope.from_session(account)
    state = st.session_state.get(STATE)
    if state is None or state["owner"]!=scope:
        state = {"owner":scope,"pending":None}
        st.session_state[STATE] = state
    notice = state.pop("note",None)
    if notice:
        (st.success if notice[0]=="success" else st.warning)(notice[1])
    if state["pending"]:
        if st.button("重試相同日誌",key="workbench_trade_note_retry"):
            _send_note(account,state)
        return
    venues = dict(VENUE_NAMES)
    if feature_enabled("GVI_HEDGE_GRID"):
        venues["grid_research"] = "網格研究成交"
    venue = st.radio("日誌來源",tuple(venues),horizontal=True,format_func=venues.get)
    if venue == "grid_research":
        _show_grid_research(account,scope)
        return
    if venue=="replay":
        _show_replay(scope)
        if feature_enabled("GVI_REPLAY_JOURNAL"):
            render_saved_replays(account)
        return
    if scope.cloud_id is None:
        st.info("請使用雲端帳號登入後讀取雲端日誌。")
        return
    if venue=="research":
        if feature_enabled("GVI_RESEARCH_JOURNAL"):
            render_research_journal(account)
        else:
            st.info("目前未啟用雲端研究日誌。")
        return
    try:
        result = request_simulation_rpc(account,"gvi_trade_journal_list",{"p_venue":venue})
        if not isinstance(result,dict) or not isinstance(result.get("trades"),list):
            raise ServiceReadError()
    except (ValueError,ServiceReadError,RuntimeError) as error:
        st.warning(failure_message(error,"目前無法讀取所選帳本。"))
        return
    trades = {(row["ledger_id"],row["trade_id"]):row for row in result["trades"]}
    if not trades:
        st.info("所選帳本目前沒有成交。" if result.get("available") else "目前未開放本帳號讀取此帳本。")
        return
    evidence = result.get("discipline")
    if (isinstance(evidence, dict) and evidence.get("sample") == len(trades)
            and all(type(evidence.get(key)) is int and 0 <= evidence[key] <= len(trades)
                    for key in ("risk", "review", "before_fill", "retrospective"))):
        render_discipline("journal", evidence)
    selected = st.selectbox(
        "最近 50 筆成交",tuple(trades),key=f"workbench_journal_{venue}",
        format_func=lambda ref: f"{trades[ref]['trade_day']} · {trades[ref]['symbol']} · {SIDES.get(trades[ref]['side'])} · {ref[1][:8]}",
    )
    trade = trades[selected]
    st.caption(f"成交來源 {ORIGINS.get(trade['origin'], '未記錄')} · 記錄時間 {trade['recorded_at']}")
    if trade.get("replaced"):
        st.info("本筆已被較新的成交版本取代，以下日誌仍連到本筆原件。")
    st.dataframe([{label:trade.get(field) for label,field in (
        ("幣別","currency"),("成交數量","quantity"),("成交單價","price"),("手續費","fee"),("稅費","tax"),
        ("引用收盤","quote_price"),("行情時間","quote_at"),("行情來源","quote_source"),
    )}],hide_index=True)
    if trade.get("event_id"):
        st.caption(f"賽事 {trade['event_id']} · 規則版本 {trade.get('rule_version') or '未記錄'}")
    if trade.get("short_rule_version"):
        st.caption(f"借券交易規則版本 {trade['short_rule_version']}")
    if trade.get("borrow_at"):
        st.caption(f"券源查核時間 {trade['borrow_at']}")
    if trade.get("forced_trigger_day"):
        st.caption(f"回補風控觸發日 {trade['forced_trigger_day']}")
    if trade.get("ai_basis"):
        basis = trade["ai_basis"]
        st.caption(f"AI 模型 {trade['model']} · 當時授權 {basis['mode']} · 交易審核 {basis['approved']}")
    if trade.get("original_note"):
        st.text(trade["original_note"])
    st.caption("日誌在成交後另行保存，原成交、原時間與原備註均保留。")
    _render_notes(account,{"p_venue":venue,"p_ledger":selected[0],"p_trade":selected[1]},state)
