"""Workstation entry point for the research workflow preview."""

from datetime import date
from decimal import Decimal
from hashlib import sha256

import streamlit as st

from .module_registry import RESEARCH_NOTES_LABEL

from .discipline_view import render_discipline
from .administration import _dual_grid_access_decision
from .backtest_job_view import render_backtest_job

from .chart_quotes import load_chart_market_quote
from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .gemini_research_view import GEMINI_MODES, SESSION_KEY as GEMINI_SESSION_KEY, render_gemini_workflow
from .hedge_evidence import HEDGE_HANDOFF_KEY
from .hedge_grid_ai_view import PROVIDER as GRID_AI_PROVIDER, render_hedge_grid_ai, show_hedge_grid_review_priority
from .hedge_grid_evidence import HedgeGridEvidence, replay_hedge_grid_archive
from .hedge_grid_trade_log import render_grid_fill_log
from .hedge_grid_watch_view import render_hedge_grid_watch
from .hedge_grid_view import STRATEGIES as GRID_STRATEGY_NAMES, render_hedge_grid_follow_up
from .institutional_evidence import INSTITUTIONAL_HANDOFF_KEY
from .local_research_view import render_local_research, show_imported_analysis
from .official_close import read_official_market_quote
from .portfolio_research import DEMO_POSITIONS
from .quote_contract import MarketQuote, QuoteKind, QuoteStatus
from .radar_research import RADAR_HANDOFF_KEY
from .research_ai import generate_content_with_retry
from .research_drafts import FEATURE as DRAFT_FEATURE, render_research_drafts
from .research_handoff import MULTI_SYMBOL_HANDOFF_KEY, VALUATION_HANDOFF_KEY
from .research_journal import read_research_journal, read_strategy_archive, save_research_journal
from .research_plan_view import PERSONAL_KEY as PLAN_PERSONAL_KEY, STEPS as PLAN_STEPS, render_research_plan
from .research_strategy import MARKET_OPTIONS, strategy_step
from .research_strategy_evidence import json_bytes, verify_saved_strategy
from .research_workflow import INSTITUTIONAL_STEP, RESEARCH_VERSION, RETRYABLE, public_ai_prompt, retry_research_step, run_research
from .research_ai_job_view import read_background_jobs, render_background_research_controls
from .risk_review import DEMO_SETTINGS


WORKFLOW_STATE = "workbench_research_runs"


def _demo_quote(symbol):
    return MarketQuote(symbol, "固定示範", QuoteKind.CHART_BAR, QuoteStatus.AVAILABLE,
                       Decimal("150"), date(2026, 1, 2), "USD")


def _signed_in_runs(account):
    owner = AccountScope.from_session(account)
    state = st.session_state.get(WORKFLOW_STATE)
    if state is None or state["owner"] != owner:
        st.session_state.pop(GEMINI_SESSION_KEY,None)
        st.session_state.pop(PLAN_PERSONAL_KEY, None)
        st.session_state.pop("workbench_research_plan_purpose", None)
        state = {"owner": owner, "runs": [], "ai": {}}
        st.session_state[WORKFLOW_STATE] = state
    return state


def _gemini_key():
    try:
        return str(st.secrets.get("GEMINI_API_KEY", "")).strip()
    except (KeyError, FileNotFoundError):
        return ""


def _read_daily_quote(ticker):
    return load_chart_market_quote(ticker, {"p": "1mo", "i": "1d"})[1]


def _study_strategy(ticker, market):
    def history(symbol):
        return load_chart_market_quote(symbol, {"p": "5y", "i": "1d"})

    return strategy_step(ticker, market, history, capture_input=feature_enabled("GVI_RESEARCH_STRATEGY_ARCHIVE"))


def _remember_run(state, run):
    state["runs"] = [run, *state["runs"][:9]]
    st.session_state["workbench_research_selected"] = run.run_id
    visible_ids = {item.run_id for item in state["runs"]}
    state["ai"] = {key: value for key, value in state["ai"].items() if key in visible_ids}
    state["local_ai"] = {key: value for key, value in state.get("local_ai",{}).items() if key in visible_ids}
    state["cloud_ai"] = {key: value for key, value in state.get("cloud_ai",{}).items() if key in visible_ids}
    state["hedge_grid_ai"] = {key:value for key,value in state.get("hedge_grid_ai",{}).items() if key in visible_ids}


def _render_saved_strategy(account, row):
    run_id = row["run_id"]
    grid_cache_key = f"workbench_archive_grid_fills_{run_id}"
    if not st.checkbox("展開策略驗證證據", key=f"workbench_research_evidence_{run_id}"):
        return
    snapshot = row["snapshot"]
    try:
        saved = read_strategy_archive(account, run_id)
        archive = saved.get("record") if isinstance(saved,dict) else None
        if (not isinstance(archive,dict) or archive.get("input_digest") != snapshot["strategy_archive"]
                or not isinstance(archive.get("result"),dict)):
            raise ServiceReadError()
    except (ValueError, KeyError, TypeError, ServiceReadError, RuntimeError):
        st.session_state.pop(grid_cache_key,None)
        st.warning("暫時無法讀取這筆研究的日線驗證證據。")
        return
    result = archive["result"]
    hedge_grid = archive.get("kind") == "hedge_grid"
    if hedge_grid:
        inputs = archive.get("input")
        if isinstance(inputs,dict):
            st.caption(f"{inputs.get('primary','')}／{inputs.get('hedge','')} · 對沖網格 · 查核 {inputs.get('checked_at','')}。")
        holdout = result.get("holdout")
        if isinstance(holdout,list) and len(holdout) == 3:
            st.caption(f"樣本外 {holdout[0]} 至 {holdout[1]}，共 {holdout[2]} 筆共同交易日。")
    st.caption(f"來源 {archive.get('source','')} · 資料查核時間 {archive.get('retrieved_at') or '未記錄'}")
    st.caption(result.get("period",""))
    st.text(result.get("assumptions",""))
    metrics = result.get("metrics")
    if not hedge_grid and isinstance(metrics,list) and all(isinstance(item,dict) for item in metrics):
        st.dataframe(metrics, hide_index=True, width="stretch")
    try:
        payload = json_bytes(saved)
    except (TypeError, ValueError):
        st.session_state.pop(grid_cache_key,None)
        st.warning("保存證據含無法辨識的欄位。")
        return
    st.download_button("下載原始驗證證據 JSON", payload, file_name=f"research-{run_id}.json",
                       mime="application/json", key=f"workbench_evidence_download_{run_id}")
    owner = AccountScope.from_session(account)
    grid_archive_identity = (owner,sha256(payload).hexdigest())
    cached = st.session_state.get(grid_cache_key)
    if cached and (not hedge_grid or cached[:2] != grid_archive_identity):
        st.session_state.pop(grid_cache_key,None)
        st.session_state.pop("workbench_grid_risk_follow_up",None)
        if hedge_grid and cached[0] == owner:
            st.warning("已保存的研究內容有變動，請重新驗證。")
        cached = None
    if not hedge_grid:
        render_backtest_job(account, run_id)
    if st.button("依保存日線重跑驗證", key=f"workbench_evidence_verify_{run_id}"):
        if hedge_grid:
            st.session_state.pop(grid_cache_key,None)
            cached = None
        try:
            if hedge_grid:
                comparison,matches = replay_hedge_grid_archive(archive,snapshot["symbol"])
            else:
                matches = verify_saved_strategy(archive,snapshot["symbol"])
        except (ValueError, KeyError, TypeError, RuntimeError, ArithmeticError) as error:
            st.warning(str(error))
        else:
            if matches:
                st.success("同一份日線、策略版本與成本設定重跑，與保存的結果一致。")
                if hedge_grid:
                    cached = (*grid_archive_identity,comparison)
                    st.session_state[grid_cache_key] = cached
            else:
                st.warning("重跑結果與原存檔有差異。保留原存檔供查核。")
    if cached and cached[:2] == grid_archive_identity:
        st.dataframe([{"策略":path["strategy"],**path["metrics"]} for path in result["paths"]],
                     hide_index=True,width="stretch")
        render_grid_fill_log(cached[2],GRID_STRATEGY_NAMES,archive["input"],key=f"workbench_archive_grid_log_{run_id}")
        if feature_enabled("GVI_HEDGE_GRID") and _dual_grid_access_decision(account, required=True)[0]:
            render_hedge_grid_follow_up(account,archive,run_id)
            if feature_enabled("GVI_HEDGE_GRID_WATCH") and archive["input"]["versions"].get("risk_history"):
                render_hedge_grid_watch(account,run_id,snapshot["symbol"])
    elif hedge_grid:
        st.caption("重新驗證成功後可查看績效與逐筆成交。")


def render_research_journal(account, run_id=None):
    try:
        entries = read_research_journal(account) if run_id is None else read_research_journal(account, run_id)
    except (ServiceReadError, ValueError, RuntimeError) as error:
        st.warning(failure_message(error, "暫時無法讀取研究日誌。"))
        return
    if not entries:
        st.info("目前找不到這筆研究。" if run_id else "尚未保存研究決策。請在執行研究後，將決策存入日誌。")
        return
    if run_id is None:
        st.caption("最近 30 筆已保存的研究決策。")
    jobs = None
    if feature_enabled("GVI_RESEARCH_AI_JOBS"):
        try:
            jobs = {job["run_id"]:job for job in read_background_jobs(account)}
        except (KeyError,TypeError,ValueError,ServiceReadError) as error:
            st.warning(failure_message(error,"目前無法讀取背景解讀工作。"))
    for row in entries:
        snapshot = row["snapshot"]
        with st.expander(f"{snapshot.get('symbol', '研究')} · {row.get('saved_at', '')}"):
            st.caption(f"研究時間 {snapshot.get('started_at', '')} · 規則版本 {snapshot.get('rule_version', '')}")
            st.text(snapshot.get("decision", ""))
            steps = snapshot.get("steps")
            if isinstance(steps, list) and all(isinstance(step, dict) for step in steps):
                st.dataframe(steps, hide_index=True, width="stretch", column_config={
                    "name": "步驟", "status": "狀態", "source": "來源", "evidence": "證據", "checked_at": "查核時間（UTC）",
                })
            if snapshot.get("ai_analysis"):
                if isinstance(snapshot["ai_analysis"],dict):
                    provider = snapshot["ai_analysis"].get("provider")
                    if isinstance(provider,str) and provider in GEMINI_MODES:
                        show_imported_analysis(snapshot["ai_analysis"],labels=GEMINI_MODES,context="待覆核")
                    elif provider == GRID_AI_PROVIDER:
                        show_hedge_grid_review_priority(snapshot["ai_analysis"])
                    else:
                        show_imported_analysis(snapshot["ai_analysis"])
                else:
                    st.caption("當時的 Gemini 解讀（待覆核）")
                    st.text(snapshot["ai_analysis"])
            if snapshot.get("strategy_archive") and feature_enabled("GVI_RESEARCH_STRATEGY_ARCHIVE"):
                _render_saved_strategy(account, row)
            if jobs is not None and snapshot.get("quote"):
                render_background_research_controls(account,row["run_id"],jobs.get(row["run_id"]))


def _render_save_journal(account, run, analyses):
    archives = {step.name:step.strategy_evidence for step in run.steps if step.strategy_evidence is not None
                and (step.strategy_evidence.get("kind") != "hedge_grid"
                     or (feature_enabled("GVI_RESEARCH_STRATEGY_ARCHIVE") and feature_enabled("GVI_HEDGE_GRID_ARCHIVE")))}
    with st.form("workbench_research_journal_save", clear_on_submit=False):
        decision = st.text_area("研究決策與原因", max_chars=1000, key=f"workbench_journal_note_{run.run_id}")
        include_ai = st.checkbox("附上當時的 AI 解讀", disabled=not analyses,
                                 key=f"workbench_journal_ai_{run.run_id}")
        if len(analyses)>1:
            choice = st.radio("附加解讀來源", tuple(analyses), horizontal=True,
                              key=f"workbench_journal_ai_source_{run.run_id}")
            chosen_analysis = analyses[choice]
        else:
            chosen_analysis = next(iter(analyses.values()),None)
        include_archive = bool(archives) and st.checkbox(
            "保存重跑所需的歷史日線與策略結果", value=True, key=f"workbench_journal_archive_{run.run_id}"
        )
        archive_name = (st.selectbox("選擇要保存的驗證快照",tuple(archives),key=f"workbench_archive_type_{run.run_id}")
                        if len(archives)>1 else next(iter(archives),None))
        submitted = st.form_submit_button("保存至研究日誌")
    if submitted:
        try:
            if include_archive:
                save_research_journal(account, run, decision, chosen_analysis if include_ai else None,
                                      archive=archives[archive_name])
            else:
                save_research_journal(account, run, decision, chosen_analysis if include_ai else None)
        except ValueError as error:
            st.warning(str(error))
        except (ServiceReadError, RuntimeError) as error:
            st.warning(failure_message(error, "暫時無法保存研究日誌，可用相同內容重試。"))
        else:
            st.success("已保存研究決策及當時查核的證據。")


def render_research_workflow(account, read_ledger, *, demo_only=False):
    st.subheader(RESEARCH_NOTES_LABEL)
    st.caption("功能測試版")
    journal_enabled = (
        not demo_only and feature_enabled("GVI_RESEARCH_JOURNAL")
        and AccountScope.from_session(account).cloud_id is not None
    )
    drafts_enabled = (
        not demo_only and feature_enabled(DRAFT_FEATURE)
        and AccountScope.from_session(account).cloud_id is not None
    )
    if journal_enabled or drafts_enabled:
        areas = ("執行研究",) + (("研究日誌",) if journal_enabled else ()) + (("私人草稿",) if drafts_enabled else ())
        area = st.radio("研究筆記區段", areas, horizontal=True, key="workbench_research_area")
        if area == "私人草稿":
            render_research_drafts(account)
            return
        if area == "研究日誌":
            render_research_journal(account)
            return
    render_discipline("research")
    state = _signed_in_runs(account)
    bundled = st.session_state.get(RADAR_HANDOFF_KEY) if feature_enabled("GVI_RADAR_WORKFLOW") else None
    radar = bundled[1] if bundled and bundled[0] == state["owner"] else None
    handoff = st.session_state.get(INSTITUTIONAL_HANDOFF_KEY) if feature_enabled("GVI_INSTITUTIONAL_WORKFLOW") else None
    institutional = handoff[1] if handoff and handoff[0] == state["owner"] else None
    hedge_handoff = st.session_state.get(HEDGE_HANDOFF_KEY)
    hedge = hedge_handoff[1] if hedge_handoff and hedge_handoff[0] == state["owner"] else None
    hedge_gate = "GVI_HEDGE_GRID" if isinstance(hedge,HedgeGridEvidence) else "GVI_HEDGE_WORKFLOW"
    if not feature_enabled(hedge_gate):
        hedge = None
    strategy_handoff = st.session_state.get(MULTI_SYMBOL_HANDOFF_KEY) if feature_enabled("GVI_MULTI_SYMBOL_STRATEGY_STUDY") else None
    multi_symbol = strategy_handoff[1] if strategy_handoff and strategy_handoff[0] == state["owner"] else None
    valuation_handoff = st.session_state.get(VALUATION_HANDOFF_KEY) if feature_enabled("GVI_TAIWAN_VALUATION_HISTORY") else None
    valuation = valuation_handoff[1] if valuation_handoff and valuation_handoff[0] == state["owner"] else None
    if not demo_only and feature_enabled("GVI_RESEARCH_AI_PLAN"):
        allowed = tuple(
            step for step in PLAN_STEPS
            if ((step != "official_close" or feature_enabled("GVI_RESEARCH_OFFICIAL_CLOSE"))
                and (step not in ("cash_budget", "portfolio_stress") or callable(read_ledger)))
        )
        render_research_plan(state, allowed, _gemini_key)
    with st.form("workbench_research_run"):
        has_handoff = any(item is not None for item in (radar, institutional, hedge, multi_symbol, valuation))
        demo = demo_only or st.checkbox("使用固定示範資料", value=not has_handoff,
                                        key="workbench_research_demo")
        symbol = st.text_input("研究股票代碼", value=None if has_handoff else "AAPL", max_chars=24,
                               key="workbench_research_symbol", disabled=demo_only,
                               help="示範模式固定使用 AAPL。")
        check_budget = st.checkbox("一併檢查現金預算", value=True, key="workbench_research_budget")
        proposed = st.number_input("預計投入金額（TWD）", min_value=0.0, value=100.0, step=50.0,
                                   key="workbench_research_amount")
        check_strategy, strategy_market = False, None
        check_scenario = False
        check_official_close = False
        include_radar = False
        include_institutional = False
        include_hedge = False
        include_multi_symbol = False
        include_valuation = False
        shocks = None
        if not demo_only:
            if feature_enabled("GVI_RESEARCH_OFFICIAL_CLOSE"):
                check_official_close = st.checkbox("一併查核正式收盤價", value=True,
                                                    key="workbench_research_official_close")
            if radar is not None:
                include_radar = st.checkbox(f"附上 {radar.symbol} 的三雷達查核證據",value=True,
                                            key="workbench_research_include_radar")
            if institutional is not None:
                include_institutional = st.checkbox(f"附上 {institutional.symbol} 的法人篩選證據", value=True,
                                                     key="workbench_research_include_institutional")
            if hedge is not None:
                include_hedge = st.checkbox(f"附上 {hedge.symbol}／{hedge.hedge_symbol} 的避險研究", value=True,
                                            key="workbench_research_include_hedge")
            if multi_symbol is not None:
                include_multi_symbol = st.checkbox("附上多標的策略比較證據", value=True,
                                                   key="workbench_research_include_multi_symbol")
            if valuation is not None:
                include_valuation = st.checkbox(f"附上 {valuation.symbol} 歷史估值",value=True,
                                                 key="workbench_research_include_valuation")
            strategy_options, market_options = st.columns(2)
            check_strategy = strategy_options.checkbox("一併驗證指標策略", key="workbench_research_strategy")
            strategy_market = market_options.selectbox(
                "策略回測市場", tuple(MARKET_OPTIONS), index=None, key="workbench_research_strategy_market",
                help="啟用策略驗證時選擇。固定示範只執行行情與現金預算查核。",
            )
            check_scenario = st.checkbox("一併執行情境壓力測試", key="workbench_research_stress",
                                        help="執行後可與其他研究步驟一起存入日誌。")
            first, second, third = st.columns(3)
            stocks = first.number_input("情境股票變動（%）",-100.0,100.0,0.0,step=1.0)
            bonds = second.number_input("情境債券變動（%）",-100.0,100.0,0.0,step=1.0)
            fx = third.number_input("情境外幣對台幣變動（%）",-100.0,100.0,0.0,step=1.0)
            if check_scenario and not demo:
                shocks = (stocks,bonds,fx)
        submitted = st.form_submit_button("執行研究")
    if submitted:
        quote_loader = _demo_quote if demo else _read_daily_quote
        ledger_loader = (lambda: (DEMO_POSITIONS, DEMO_SETTINGS, "固定示範帳本")) if demo else read_ledger
        try:
            if not demo and check_strategy and strategy_market is None:
                raise ValueError("請先選擇策略回測的市場。")
            if include_hedge and not demo and hedge.grid:
                allowed, message = _dual_grid_access_decision(account, required=isinstance(hedge, HedgeGridEvidence))
                if not allowed:
                    raise ValueError(message)
            run = run_research("AAPL" if demo else (symbol or ""), quote_loader,
                               read_ledger=ledger_loader if check_budget or shocks is not None else None,
                               proposed=proposed, demo=demo, scenario=shocks, scenario_only=not check_budget,
                               study_strategy=_study_strategy if check_strategy and not demo else None,
                               strategy_market=strategy_market if check_strategy and not demo else None,
                               radar_evidence=radar if include_radar and not demo else None,
                               institutional_evidence=institutional if include_institutional and not demo else None,
                               hedge_evidence=hedge if include_hedge and not demo else None,
                               multi_symbol_evidence=multi_symbol if include_multi_symbol and not demo else None,
                               valuation_evidence=valuation if include_valuation and not demo else None,
                               read_official_close=(lambda ticker: read_official_market_quote(ticker, account))
                               if check_official_close and not demo else None)
        except ValueError as error:
            st.warning(str(error))
        else:
            _remember_run(state, run)
    if not state["runs"]:
        return

    runs = {item.run_id: item for item in state["runs"]}
    if st.session_state.get("workbench_research_selected") not in runs:
        st.session_state["workbench_research_selected"] = next(iter(runs))
    selected = st.selectbox("本次登入的研究紀錄", tuple(runs), key="workbench_research_selected",
                            format_func=lambda key: f"{runs[key].symbol} · "
                            f"{'示範' if runs[key].demo else '實際資料'} · {key[:8]}")
    run = runs[selected]
    st.caption(f"規則版本 {RESEARCH_VERSION}。示範與實際資料各自標示，登出後清除研究紀錄。")
    if run.previous_run_id:
        st.caption(f"重試自研究 {run.previous_run_id[:8]}，沿用其餘步驟的原始資料。")
    st.dataframe([{
        "步驟": step.name, "狀態": step.status, "來源": step.source, "證據": step.evidence,
        "查核時間（UTC）": step.checked_at,
    } for step in run.steps], hide_index=True, width="stretch")
    if not run.demo:
        for step in run.steps:
            if step.status in RETRYABLE and step.name != INSTITUTIONAL_STEP:
                def retry(step_name=step.name):
                    attempt = retry_research_step(
                        run, step_name, _read_daily_quote, read_ledger, _study_strategy,
                        read_official_close=lambda ticker: read_official_market_quote(ticker, account, refresh=True),
                    )
                    _remember_run(state, attempt)

                st.button(f"重試{step.name}", key=f"workbench_research_retry_{step.name}", on_click=retry)

    if not run.demo and run.quote is not None and run.quote.status is not QuoteStatus.UNAVAILABLE:
        if feature_enabled("GVI_RESEARCH_GEMINI_OPTIONS"):
            output = state.setdefault("cloud_ai",{}).setdefault(run.run_id,{})
            render_gemini_workflow(run,output,_gemini_key)
        else:
            st.caption("Gemini 解讀使用此任務的公開行情資料。")
            key = _gemini_key()
            if not key:
                st.info("目前未設定 Gemini。可繼續查看上方的程式查核結果。")
            elif st.button("請 Gemini 解讀公開行情", key="workbench_research_generate"):
                try:
                    result = generate_content_with_retry(public_ai_prompt(run), key)
                    if not isinstance(result, str) or not result.strip():
                        raise ValueError("Empty response")
                except Exception:
                    st.error("Gemini 暫時無法完成解讀，可稍後重試。")
                else:
                    state["ai"][run.run_id] = result
            if run.run_id in state["ai"]:
                st.markdown("#### Gemini 解讀（待覆核）")
                st.write(state["ai"][run.run_id])
        if feature_enabled("GVI_LOCAL_RESEARCH_AI"):
            render_local_research(run,state.setdefault("local_ai",{}))

    hedge_review = None
    if not run.demo and feature_enabled("GVI_HEDGE_GRID"):
        hedge_archive = next((step.strategy_evidence for step in run.steps if step.strategy_evidence
                              and step.strategy_evidence.get("kind") == "hedge_grid"),None)
        if hedge_archive:
            allowed, _ = _dual_grid_access_decision(account, required=True)
            if allowed:
                ai_state = state.setdefault("hedge_grid_ai",{}).setdefault(run.run_id,{})
                hedge_review = render_hedge_grid_ai(hedge_archive,ai_state,widget_key=f"workbench_hedge_review_{run.run_id}")
    if journal_enabled and not run.demo:
        analyses = {GEMINI_MODES[mode]: result for mode,result in state.get("cloud_ai",{}).get(run.run_id,{}).items()}
        if run.run_id in state["ai"]:
            analyses["Gemini"] = state["ai"][run.run_id]
        if run.run_id in state.get("local_ai",{}):
            analyses["本機 AI"] = state["local_ai"][run.run_id]
        if hedge_review:
            analyses["Gemini 對沖網格"] = hedge_review
        _render_save_journal(account, run, analyses)
