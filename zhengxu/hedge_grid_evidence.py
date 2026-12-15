"""Capture replayable hedge-grid evidence from the comparison inputs and results."""

from dataclasses import asdict, dataclass, replace
from datetime import date
from decimal import Decimal
from hashlib import sha256
from math import isfinite, ulp
import re

import numpy as np
import pandas as pd

from .asset_state import ledger_number
from .fixed_grid_study import FIXED_GRID_VERSION, GridPlan
from .grid_market_regime import GRID_MARKET_RULE_VERSION, GridMarketPolicy, classify_grid_market
from .hedge_evidence import HedgeEvidence
from .hedge_grid_comparison import (
    GRID_COMPARISON_VERSION, HEDGE_RISK_HISTORY_VERSION, HISTORICAL_STRESS_VERSION, RISK_WINDOW,
    GridPortfolioAllocation, GridStressScenario, compare_hedge_grid, comparison_metrics, hedge_risk_history,
    historical_grid_stress, historical_hedge_effects, stress_grid_comparison,
)
from .hedge_grid_history import HISTORY_SOURCE, read_hedge_grid_history
from .hedge_grid_history_codec import CODEC_VERSION, decode_history_rows, encode_history_rows
from .hedge_grid_study import HEDGE_GRID_VERSION, HedgeGridPlan
from .hedge_study import HEDGE_RULE_VERSION
from .research_strategy_evidence import json_bytes


SCHEMA = 1
FIELDS = ("Open","High","Low","Close","Volume","Adj Close","Dividends","Stock Splits")
ADJUSTED_PRICE_INDEX = FIELDS.index("Adj Close")
BASE_VERSIONS = {"hedge":HEDGE_GRID_VERSION, "comparison":GRID_COMPARISON_VERSION,
                 "markets":GRID_MARKET_RULE_VERSION, "traditional_grid":FIXED_GRID_VERSION,
                 "four_level_risk":HEDGE_RULE_VERSION}
RISK_VERSIONS = {**BASE_VERSIONS, "risk_history":HEDGE_RISK_HISTORY_VERSION}
HISTORICAL_STRESS_VERSIONS = {**RISK_VERSIONS, "historical_stress":HISTORICAL_STRESS_VERSION}
POSITION_STRESS_VERSIONS = {**HISTORICAL_STRESS_VERSIONS, "position_stress":"2"}
MARKET_EVIDENCE_VERSIONS = {**POSITION_STRESS_VERSIONS, "market_decision_evidence":"1"}
PACKED_VERSIONS = {**MARKET_EVIDENCE_VERSIONS, "history_codec":CODEC_VERSION}
ANNUALIZATION_VERSIONS = {**PACKED_VERSIONS, "annualization_basis":"opening_nav_close"}
CONFIGURED_CORRELATION_VERSIONS = {**ANNUALIZATION_VERSIONS, "configured_correlation":"1"}
VERSIONS = {**CONFIGURED_CORRELATION_VERSIONS, "historical_hedge_effects":"1"}
INDEPENDENT_FUNDING_VERSIONS = {**VERSIONS, "funding_model":"independent_1"}
MARKET_MEASUREMENTS = ("short_move_pct", "long_move_pct", "annual_volatility_pct", "latest_move_pct")
LEGACY_STRESS_CASES = (
    GridStressScenario("反向避險情境",-20,15),
    GridStressScenario("同跌與相關性失效情境",-20,-15),
)
GRID_STRESS_CASES = (
    GridStressScenario("主標的下跌，避險標的上漲",-20,15,0),
    GridStressScenario("主標的與避險標的同跌",-20,-15,0),
    GridStressScenario("組合普跌，避險標的同跌",-20,-15,-20),
)


@dataclass(frozen=True)
class HedgeGridEvidence(HedgeEvidence):
    archive: dict


class NoNewHedgeSession(ValueError):
    pass


class HedgeHistoryRevision(ValueError):
    pass


class HedgeArchiveReplayError(ValueError):
    """The saved evidence could not be validated before reading new history."""


def _digest(payload):
    return sha256(json_bytes(payload)).hexdigest()


def _decimal_strings(value):
    if isinstance(value, (Decimal, float)):
        return str(value)
    if isinstance(value, dict):
        return {key:_decimal_strings(item) for key,item in value.items()}
    if isinstance(value, (list,tuple)):
        return [_decimal_strings(item) for item in value]
    return value


def _encode_values(values):
    return [None if pd.isna(value) else float(value).hex() for value in values]


def _risk_record(result):
    paths = {}
    for path in result.paths:
        if not path.hedge_marks:
            continue
        risk = hedge_risk_history(result,path.strategy)
        fields = {
            column: _encode_values(risk[column])
            for column in risk if column not in ("decision_as_of","status")
        }
        fields["decision_as_of"] = [day.date().isoformat() if pd.notna(day) else None for day in risk["decision_as_of"]]
        fields["status"] = risk["status"].tolist()
        paths[path.strategy] = {
            "sha256":_digest({"sessions":[day.date().isoformat() for day in risk.index], **fields}),
            "latest":{column:values[-1] for column,values in fields.items()},
        }
    return {"volatility_sessions":RISK_WINDOW,"strategies":paths}


def _market_decision_record(sessions, market, policy):
    held = market.loc[sessions]
    observed = [seen.date().isoformat() if pd.notna(seen) else None for seen in held["observed_through"]]
    fields = {column:_encode_values(held[column]) for column in MARKET_MEASUREMENTS}
    reason = "included_regime"
    last = held.iloc[-1]
    if last.status == "grid_unsuitable":
        reason = "excluded_regime" if last.regime not in policy.eligible_regimes else "structure_veto"
    elif last.status == "insufficient_evidence":
        if last.regime != "undetermined":
            reason = "missing_structure"
        else:
            reason = "missing_history" if pd.isna(last.short_move_pct) else "unclear_direction"
    end = sessions[-1].date().isoformat()
    coverage = held["status"].value_counts().to_dict()
    return {
        "session":end, "observed_through":observed[-1], "reason":reason,
        "coverage":{status:int(coverage.get(status,0)) for status in
                    ("eligible_for_research", "grid_unsuitable", "insufficient_evidence")},
        "latest":{name:values[-1] for name,values in fields.items()},
        "sha256":_digest({"sessions":[day.date().isoformat() for day in sessions], "observed_through":observed,
                          "regimes":held["regime"].tolist(), "status":held["status"].tolist(), **fields}),
    }


def _comparison_record(result, market, benchmark, policy, *, versions):
    stress_cases = GRID_STRESS_CASES if "position_stress" in versions else LEGACY_STRESS_CASES
    legacy_annualization = "annualization_basis" not in versions
    record = {
        "initial_capital": str(result.initial_capital),
        "calibration": [stamp.date().isoformat() for stamp in (result.calibration_start,result.calibration_end)],
        "holdout": [result.sessions[0].date().isoformat(),result.sessions[-1].date().isoformat(),len(result.sessions)],
        "traditional_plan": _decimal_strings(asdict(result.traditional_plan)),
        "dual_levels": _decimal_strings(result.dual_levels),
        "market_regime": market.iloc[-1]["regime"],
        "market_status": market.iloc[-1]["status"],
        "market_evidence_sha256": _digest(market.loc[result.sessions,["regime","status"]].to_numpy().tolist()),
        "stress": _decimal_strings(stress_grid_comparison(result, stress_cases)),
        "paths": [{"strategy":path.strategy, "metrics":_decimal_strings(
                       comparison_metrics(result,path,legacy_annualization=legacy_annualization)),
                   "hedge_flags": {status:sum(mark.status == status for mark in path.hedge_marks)
                                   for status in ("insufficient_evidence","hedge_unsuitable","evidence_available")},
                   "nav_sha256":_digest([str(value) for value in path.equity]),
                   "fill_count":len(path.fills),
                   "fills_sha256":_digest([[fill.session.date().isoformat(),
                                            fill.signal_session.date().isoformat() if fill.signal_session is not None else None,
                                            fill.symbol,fill.sleeve,str(fill.quantity),str(fill.price),str(fill.cost)]
                                           for fill in path.fills])}
                  for path in result.paths],
    }
    if "funding_model" in versions:
        record["funding"] = _decimal_strings({
            "primary":result.primary_budget,
            "hedge":result.hedge_budget,
            "idle":result.initial_capital - result.primary_budget - result.hedge_budget,
        })
    if "risk_history" in versions:
        record["risk_history"] = _risk_record(result)
    if "historical_stress" in versions:
        threshold = ledger_number(policy.extreme_daily_move_pct).normalize()
        days = historical_grid_stress(result, benchmark, threshold)
        rising = sum(row["benchmark_pct"] > 0 for row in days)
        record["historical_stress"] = {
            "threshold_pct": str(threshold),
            "evaluated_sessions": len(result.sessions),
            "up_sessions": rising,
            "down_sessions": len(days) - rising,
            "sha256": _digest(_decimal_strings(days)),
        }
        if "historical_hedge_effects" in versions:
            record["historical_stress"]["paired_hedge_effects"] = _decimal_strings(
                historical_hedge_effects(result.paths, days)
            )
    if "market_decision_evidence" in versions:
        record["market_decision_evidence"] = _market_decision_record(result.sessions, market, policy)
    return record


def _comparison_matches(expected, stored):
    if expected == stored:
        return True
    if not isinstance(stored, dict) or not isinstance(stored.get("paths"), list):
        return False
    if len(stored["paths"]) != len(expected["paths"]):
        return False
    paths = []
    for computed, saved in zip(expected["paths"], stored["paths"], strict=True):
        if not isinstance(saved, dict) or not isinstance(saved.get("metrics"), dict):
            return False
        metrics = saved["metrics"].copy()
        # NumPy's log and expm1 results can differ slightly across platforms.
        # Calmar uses that annualized return. Keep all other evidence exact.
        for name in ("annualized_return", "calmar"):
            actual, recorded = computed["metrics"][name], metrics.get(name)
            if actual == recorded or not isinstance(recorded, str) or actual is None:
                continue
            try:
                value, reference = float(recorded), float(actual)
            except ValueError:
                return False
            if isfinite(value) and isfinite(reference) and abs(value - reference) <= 8 * ulp(reference):
                metrics[name] = actual
        paths.append({**saved, "metrics": metrics})
    return expected == {**stored, "paths": paths}


def _history_record(history):
    return {
        "primary": history.primary, "hedge": history.hedge, "currency": history.currency,
        "exchange": history.exchange_reference, "market_symbol": history.market_symbol,
        "calendar_sources": list(history.calendar_sources), "checked_at": history.observed_at,
        "verified_exchange_gaps": {symbol:list(dates) for symbol,dates in history.exchange_price_days.items()},
        "history_digests": history.digests,
        "dates": [stamp.date().isoformat() for stamp in history.market.index],
        "histories": {symbol:[_encode_values(row) for row in bars.loc[:,FIELDS].to_numpy()]
                      for symbol,bars in history.histories.items()},
        "market_close": _encode_values(history.market),
    }


def price_only_display(result, market, benchmark, market_policy, hedge_plan):
    """UI metadata only, not a restorable history/evidence packet."""
    return {
        "input": {
            "hedge_plan": {"mode": hedge_plan.mode},
            "market_policy": _decimal_strings(asdict(market_policy)),
        },
        "result": _comparison_record(result, market, benchmark, market_policy,
                                     versions=INDEPENDENT_FUNDING_VERSIONS if result.primary_budget is not None else VERSIONS),
    }


def capture_hedge_grid(history, result, market, grid, hedge_plan, costs, market_policy, portfolio, names,
                       *, preceding=None):
    if history.price_only:
        raise ValueError("僅價格試算不能建立已核對的研究快照。")
    plan = asdict(hedge_plan)
    if hedge_plan.primary_budget is None:
        plan.pop("primary_budget")
        versions = VERSIONS
    else:
        versions = INDEPENDENT_FUNDING_VERSIONS
    inputs = {
        **_history_record(history), "versions": versions,
        "grid": _decimal_strings(asdict(grid)), "hedge_plan": _decimal_strings(plan),
        "market_policy": _decimal_strings({**asdict(market_policy),
                                            "eligible_regimes": sorted(market_policy.eligible_regimes)}),
        "grid_costs": _decimal_strings(tuple(costs)),
        "portfolio_weights": [[key,str(value)] for key,value in portfolio.weights.items()] if portfolio else [],
        "portfolio_grid_share_pct": str(portfolio.grid_share_pct) if portfolio else None,
    }
    inputs["histories"] = {symbol:encode_history_rows(rows) for symbol,rows in inputs["histories"].items()}
    if preceding is not None:
        inputs["preceding"] = preceding
    archive = {
        "schema": SCHEMA, "kind": "hedge_grid", "input": inputs, "input_digest": _digest(inputs),
        "runtime": {"numpy":np.__version__,"pandas":pd.__version__},
        "result": _comparison_record(result, market, history.market, market_policy, versions=versions),
    }
    start,end,_ = archive["result"]["holdout"]
    summary = [
        f"{history.primary}／{history.hedge} · {history.currency} · 樣本外 {start} 至 {end}。",
        f"研究本金 {result.initial_capital:,.2f}，避險預留 {Decimal(str(hedge_plan.reserve)):,.2f}，"
        f"研究模式 {names[f'hedge_{hedge_plan.mode}']}。",
        f"版本 網格比較 {GRID_COMPARISON_VERSION}，對沖 {HEDGE_GRID_VERSION}，"
        f"市場判定 {GRID_MARKET_RULE_VERSION}。年化期間自共同本金所屬收盤日至期末。",
        f"參照日曆 {history.exchange_reference}，市場基準 {history.market_symbol}，"
        f"最後研究日環境 {market.iloc[-1]['regime']}，研究狀態 {market.iloc[-1]['status']}。",
        "使用收盤估值、次日模擬成交，現金分配權益與資金分開。",
    ]
    for path in result.paths:
        metrics = comparison_metrics(result,path)
        summary.append(f"{names[path.strategy]}期末 {metrics['ending_equity']:,.2f}，"
                       f"累積報酬 {metrics['cumulative_return']:.2%}，最大回撤 {metrics['max_drawdown']:.2%}，"
                       f"成交成本 {metrics['transaction_costs']:,.2f}，避險損益 {metrics['hedge_pnl']:,.2f}。")
    summary.append(f"同行情、版本及研究設定 SHA-256 {archive['input_digest']}。")
    return HedgeGridEvidence(history.primary,history.hedge,history.observed_at,True,HISTORY_SOURCE,"\n".join(summary),
                             archive)


def _restore_values(values, size):
    if (not isinstance(values,list) or len(values) != size
            or any(value is not None and (not isinstance(value,str) or len(value)>30) for value in values)):
        raise ValueError("歷史證據欄位或精度不符。")
    rows = [float.fromhex(value) if value is not None else np.nan for value in values]
    if np.isinf(rows).any():
        raise ValueError("歷史證據含無效資料。")
    return rows


def _study_parameters(inputs, bars):
    hedge_plan_fields = inputs["hedge_plan"]
    if ("primary_budget" in hedge_plan_fields) != ("funding_model" in inputs["versions"]):
        raise ValueError("資金版本與研究參數不符。")
    hedge_plan = HedgeGridPlan(**hedge_plan_fields)
    if "funding_model" in inputs["versions"] and hedge_plan.primary_budget is None:
        raise ValueError("新版研究缺少主要策略資金。")
    policy = {**inputs["market_policy"]}
    policy["eligible_regimes"] = frozenset(policy["eligible_regimes"])
    weights = dict(inputs["portfolio_weights"])
    allocation = (GridPortfolioAllocation(inputs["portfolio_grid_share_pct"],weights,
                                          {symbol:bars[symbol] for symbol in weights}) if weights else None)
    return GridPlan(**inputs["grid"]), hedge_plan, GridMarketPolicy(**policy), allocation


def _compare_history(inputs, bars, benchmark, grid, hedge_plan, allocation, *, observe_configured_modes):
    primary, hedge = bars[inputs["primary"]], bars[inputs["hedge"]]
    return compare_hedge_grid(primary,hedge["Close"],grid,hedge_plan,inputs["grid_costs"],
                              extra_mode=hedge_plan.mode,market_close=benchmark,portfolio_allocation=allocation,
                              hedge_distributions=hedge["Dividends"],hedge_symbol=inputs["hedge"],
                              observe_configured_modes=observe_configured_modes)


def _archive_history_rows(inputs):
    raw = inputs["histories"]
    count = len(inputs["dates"])
    if (not isinstance(raw, dict) or not 81 <= count <= 1350 or not 2 <= len(raw) <= 10):
        raise ValueError("儲存證據的交易日或標的數量超出支援範圍。")
    if inputs["versions"].get("history_codec") == CODEC_VERSION:
        return {symbol:decode_history_rows(value, count) for symbol,value in raw.items()}
    return raw


def replay_hedge_grid_archive(archive, expected_symbol=None):
    if not isinstance(archive,dict) or archive.get("schema") != SCHEMA or archive.get("kind") != "hedge_grid":
        raise ValueError("目前無法辨識對沖網格證據格式。")
    inputs = archive.get("input")
    if (not isinstance(inputs,dict) or archive.get("input_digest") != _digest(inputs)
            or (expected_symbol is not None and inputs.get("primary") != expected_symbol)):
        raise ValueError("對沖網格證據與原始輸入指紋不符。")
    versions = inputs.get("versions")
    if versions not in (BASE_VERSIONS, RISK_VERSIONS, HISTORICAL_STRESS_VERSIONS,
                        POSITION_STRESS_VERSIONS, MARKET_EVIDENCE_VERSIONS, PACKED_VERSIONS,
                        ANNUALIZATION_VERSIONS, CONFIGURED_CORRELATION_VERSIONS, VERSIONS, INDEPENDENT_FUNDING_VERSIONS):
        raise ValueError("目前版本無法重跑這份研究。")
    try:
        days = inputs["dates"]
        raw = _archive_history_rows(inputs)
        if "preceding" in inputs:
            parent = inputs["preceding"]
            if (versions == BASE_VERSIONS or not isinstance(parent,dict)
                    or set(parent) != {"input_digest","last_session","adjusted_close_revision_days"}
                    or not re.fullmatch(r"[a-f0-9]{64}",str(parent["input_digest"])) or parent["last_session"] not in days[80:-1]):
                raise ValueError("續查快照的原始期間或指紋無法辨識。")
            revisions = parent["adjusted_close_revision_days"]
            if (not isinstance(revisions,dict) or not revisions.keys() <= raw.keys()
                    or any(type(count) is not int or not 1 <= count <= days.index(parent["last_session"])+1
                           for count in revisions.values())):
                raise ValueError("續查快照含無法核對的調整價修訂筆數。")
        index = pd.DatetimeIndex(days)
        bars = {symbol:pd.DataFrame([_restore_values(row,len(FIELDS)) for row in values],index=index,columns=FIELDS)
                for symbol,values in raw.items()}
        benchmark = pd.Series(_restore_values(inputs["market_close"],len(days)),index=index)
        grid, hedge_plan, policy, allocation = _study_parameters(inputs,bars)
        regimes = classify_grid_market(benchmark,policy)
        result = _compare_history(inputs,bars,benchmark,grid,hedge_plan,allocation,
                                  observe_configured_modes="configured_correlation" in versions)
    except (KeyError,TypeError,ArithmeticError) as error:
        raise ValueError("對沖網格證據缺少可重跑的輸入。") from error
    record = _comparison_record(result, regimes, benchmark, policy, versions=versions)
    return result, _comparison_matches(record, archive.get("result"))


def verify_hedge_grid_archive(archive, expected_symbol=None):
    return replay_hedge_grid_archive(archive,expected_symbol)[1]


def extend_hedge_grid_archive(archive, expected_symbol, end, names, *, read_history=read_hedge_grid_history):
    try:
        previous, matches = replay_hedge_grid_archive(archive,expected_symbol)
    except ValueError as error:
        raise HedgeArchiveReplayError(str(error)) from error
    if not matches:
        raise HedgeArchiveReplayError("原快照重跑結果有差異，暫停續查。")
    inputs = archive["input"]
    start, through = map(date.fromisoformat,(inputs["dates"][0],inputs["dates"][-1]))
    if end <= through:
        raise ValueError("續查日期須晚於原快照最後交易日。")
    history = read_history(inputs["primary"],inputs["hedge"],start,end,
                           portfolio_symbols=tuple(dict(inputs["portfolio_weights"])))
    current = _history_record(history)
    count = len(inputs["dates"])
    if any(inputs[key] != current[key] for key in ("primary","hedge","currency","exchange","market_symbol")):
        raise ValueError("續查標的或市場與原快照不符。")
    past_sources = {symbol:[day for day in days if day<=through.isoformat()]
                    for symbol,days in current["verified_exchange_gaps"].items()}
    if (current["dates"][:count]!=inputs["dates"] or current["market_close"][:count]!=inputs["market_close"]
            or {symbol:days for symbol,days in past_sources.items() if days}!=inputs["verified_exchange_gaps"]
            or current["histories"].keys()!=inputs["histories"].keys()):
        raise HedgeHistoryRevision("歷史行情、公司事件或來源已修訂，請保留原快照並另開研究。")
    adjusted_close_revisions = {}
    for symbol, rows in _archive_history_rows(inputs).items():
        revisions = 0
        for old,new in zip(rows,current["histories"][symbol][:count],strict=True):
            if (old[:ADJUSTED_PRICE_INDEX] != new[:ADJUSTED_PRICE_INDEX]
                    or old[ADJUSTED_PRICE_INDEX+1:] != new[ADJUSTED_PRICE_INDEX+1:]):
                raise HedgeHistoryRevision("歷史行情或公司事件已修訂，請保留原快照並另開研究。")
            revisions += old[ADJUSTED_PRICE_INDEX] != new[ADJUSTED_PRICE_INDEX]
        if revisions:
            adjusted_close_revisions[symbol] = revisions
    if len(current["dates"]) == count:
        raise NoNewHedgeSession("目前沒有新增且已收盤的共同交易日。")
    grid, hedge_plan, policy, allocation = _study_parameters(inputs,history.histories)
    market = classify_grid_market(history.market,policy)
    result = _compare_history(inputs,history.histories,history.market,grid,hedge_plan,allocation,
                              observe_configured_modes=True)
    sessions = len(previous.sessions)
    previously_observed = "configured_correlation" in inputs["versions"]

    def prior_marks(path):
        marks = path.hedge_marks[:sessions]
        if not previously_observed and path.strategy in ("hedge_fixed","hedge_dynamic"):
            return tuple(replace(mark,correlation=None) for mark in marks)
        return marks

    if (not result.sessions[:sessions].equals(previous.sessions) or
            any(old.strategy!=new.strategy or old.equity!=new.equity[:sessions]
                or old.hedge_marks!=prior_marks(new) or old.fills!=new.fills[:len(old.fills)]
                for old,new in zip(previous.paths,result.paths,strict=True))):
        raise HedgeHistoryRevision("既有交易日的模擬結果出現差異，暫停續查。")
    evidence = capture_hedge_grid(history,result,market,grid,hedge_plan,inputs["grid_costs"],policy,allocation,names,
                                  preceding={"input_digest":archive["input_digest"],"last_session":through.isoformat(),
                                             "adjusted_close_revision_days":adjusted_close_revisions})
    return result, evidence
