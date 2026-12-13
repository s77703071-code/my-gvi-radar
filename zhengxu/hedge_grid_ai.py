"""Evidence-based explanations with optional model ordering of verified observations."""

from dataclasses import dataclass
from decimal import Decimal
import json

from .asset_state import ledger_number
from .grid_market_regime import MARKET_DECISION_REASONS
from .hedge_grid_comparison import unhedged_grid_reference
from .hedge_grid_study import meets_inverse_correlation
from .research_ai import generate_content_with_retry
from .research_strategy_evidence import json_bytes


AI_VERSION = "hedge-grid-review-1"
ORDER_SCHEMA = {"type":"object","properties":{"priority":{
    "type":"array","items":{"type":"string"},"minItems":7,"maxItems":7
}},"required":["priority"]}
SECTION_LABELS = {
    "environment":"市場環境", "suitability":"網格適配性", "drawdown":"避險必要性與回撤",
    "returns":"策略成本與效益", "failure":"相關性失效與壓力測試",
    "validation":"樣本外驗證結果", "limits":"證據限制",
}
REGIME_LABELS = {"uptrend":"上漲趨勢","downtrend":"下跌趨勢","range":"區間震盪","transition":"趨勢轉換",
                 "high_volatility":"高波動行情","extreme":"極端行情","undetermined":"無法有效辨識"}
SUITABILITY_LABELS = {"eligible_for_research":"可進一步研究","grid_unsuitable":"不適合網格",
                      "insufficient_evidence":"證據不足"}


@dataclass(frozen=True)
class HedgeGridObservation:
    tag: str
    plain: str
    technical: str


def _direction(delta, positive, negative, even):
    return positive if delta > 0 else negative if delta < 0 else even


def _recent_volatility(mark, window):
    reference, hedged = (mark[field] for field in ("unhedged_volatility","hedged_volatility"))
    if reference is None or hedged is None:
        note = f"最近 {window} 個共同交易日的波動資料不足。"
        return note, note
    reference, hedged = map(float.fromhex,(reference,hedged))
    change = _direction(reference - hedged,"較小","較大","相同")
    return (f"最近 {window} 個共同交易日，對沖後的日波動{change}。",
            f"最近 {window} 個共同交易日的日報酬標準差依序為 {reference:.2%} 與 {hedged:.2%}。")


def _recent_correlation(mark, plan):
    if mark["correlation"] is None or not mark["decision_as_of"]:
        note = "最後一個樣本外交易日缺少可用的相關性證據。"
        return note, note
    coefficient = float.fromhex(mark["correlation"])
    details = f"用截至 {mark['decision_as_of']} 收盤的資料，相關係數為 {coefficient:+.3f}。"
    minimum = ledger_number(plan.get("minimum_inverse_correlation"))
    if minimum is None or not 0 <= minimum <= 1:
        note = "快照未記錄可用的反向相關門檻。"
        return note, details + note
    qualified = meets_inverse_correlation(coefficient, minimum)
    plain = "最後一日的反向相關達到設定門檻。" if qualified else "最後一日的反向相關未達設定門檻。"
    verdict = "符合" if qualified else "未達"
    details += f"係數須為負且反向強度達 {minimum}，本次{verdict}門檻。"
    if plan["mode"] in ("fixed", "dynamic"):
        plain += "固定或動態配置仍依原規則。"
        details += "此係數用於巡檢，部位仍依原配置規則。"
    return plain, details


def _historical_stress_review(record, strategy, baseline_name):
    up, down = record["up_sessions"], record["down_sessions"]
    if not up and not down:
        note = "樣本外沒有達到市場變動門檻的交易日，極端行情證據不足。"
        return note, note
    coverage = f"樣本外達到市場變動門檻的急漲 {up} 日、急跌 {down} 日。"
    effects = record.get("paired_hedge_effects", {}).get(strategy)
    if effects is None:
        return coverage, coverage
    plain, details = [], []
    for direction, label in (("up","急漲"), ("down","急跌")):
        effect = effects[direction]
        if effect["mean_difference_pct_points"] is None:
            plain.append(f"{label}缺少樣本。")
            continue
        average = Decimal(effect["mean_difference_pct_points"])
        direction_label = _direction(average,"較高","較低","相同")
        plain.append(f"{label}日的平均單日報酬{direction_label}。")
        details.append(f"{label}日平均差 {average:+.2f} 個百分點，"
                       f"較高 {effect['outperformed']} 日、較低 {effect['underperformed']} 日、"
                       f"相同 {effect['equal']} 日。")
    return (
        coverage + f"與{baseline_name}相比，" + "".join(plain),
        coverage + f"相對於{baseline_name}的同日淨值報酬差。" + "".join(details) +
        "只計入本次樣本外區間已觀察到的急漲急跌日。",
    )


def hedge_grid_observations(archive):
    result = archive["result"]
    paths = {path["strategy"]:path for path in result["paths"]}
    plan = archive["input"]["hedge_plan"]
    selected_id = "hedge_" + plan["mode"]
    base_id = unhedged_grid_reference(selected_id)
    baseline_name = "未對沖的持倉與網格組合" if base_id == "portfolio_unhedged" else "未對沖的雙策略網格"
    base = paths[base_id]["metrics"]
    selected_path = paths[selected_id]
    selected = selected_path["metrics"]
    dd_base, dd_hedge = (Decimal(item["max_drawdown"]) for item in (base,selected))
    nav_delta = Decimal(selected["ending_equity"]) - Decimal(base["ending_equity"])
    cost = Decimal(selected["transaction_costs"]) - Decimal(base["transaction_costs"])
    status = result["market_status"]
    regime = result["market_regime"]
    market_decision = result.get("market_decision_evidence")
    rule_basis = MARKET_DECISION_REASONS[market_decision["reason"]] if market_decision else "此判定只適用於所列市場證據。"
    observation_date = (f"資料截至 {market_decision['observed_through']} 收盤。"
                        if market_decision and market_decision["observed_through"] else "")
    dates = result["holdout"]
    dd_label = _direction(dd_base-dd_hedge,"回撤較小","回撤較大","回撤相同")
    nav_label = _direction(nav_delta,"淨值較高","淨值較低","淨值相同")
    plain_volatility = technical_volatility = plain_correlation = technical_correlation = ""
    if risk := result.get("risk_history"):
        mark = risk["strategies"][selected_id]["latest"]
        plain_volatility, technical_volatility = _recent_volatility(mark,risk["volatility_sessions"])
        plain_correlation, technical_correlation = _recent_correlation(mark, plan)
    base_stress, selected_stress = ({row["scenario"]:Decimal(row["change_pct"]) for row in result["stress"]
                                     if row["strategy"] == name} for name in (base_id,selected_id))
    stress_labels = {
        scenario:_direction(selected_stress[scenario] - base_stress[scenario],"較有利","較不利","相同")
        for scenario in base_stress
    }
    flags = selected_path["hedge_flags"]
    unavailable = flags["insufficient_evidence"] + flags["hedge_unsuitable"]
    coverage = (f"對沖證據不足 {flags['insufficient_evidence']} 日，"
                f"未達對沖條件 {flags['hedge_unsuitable']} 日。")
    stress_summary = "；".join(f"{name}下與未對沖基準相比{assessment}" for name,assessment in stress_labels.items())
    numeric_stress = "；".join(
        f"{name}淨值變動為 {base_stress[name]:.2f}%／{selected_stress[name]:.2f}%"
        for name in base_stress
    )
    stress_scope = ("主標的、其他持倉與避險標的分別套用價格假設，同一標的採相同變動。"
                    if "position_stress" in archive["input"]["versions"] else "")
    plain_history = technical_history = ""
    if historical := result.get("historical_stress"):
        plain_history, technical_history = _historical_stress_review(historical, selected_id, baseline_name)
    return {
        "environment":HedgeGridObservation(regime,f"驗證期最後一日屬於{REGIME_LABELS[regime]}。",
                                            f"依規則版本 {archive['input']['versions']['markets']}，"
                                            f"用截至前一交易日的市場收盤判定為{REGIME_LABELS[regime]}。{observation_date}"),
        "suitability":HedgeGridObservation(status,f"依本次設定，這段最後一日的判定是{SUITABILITY_LABELS[status]}。",
                                            f"適配性門檻的判定為{SUITABILITY_LABELS[status]}。{rule_basis}"),
        "drawdown":HedgeGridObservation(dd_label,f"相較{baseline_name}，所選對沖方式在歷史樣本中{dd_label}。"
                                        f"{plain_volatility}",
                                        f"未對沖與對沖的最大回撤依序為 {dd_base:.2%} 與 {dd_hedge:.2%}。"
                                        f"以完整資產淨值計算。{technical_volatility}"),
        "returns":HedgeGridObservation(nav_label,f"計入交易成本後，所選對沖方式的歷史期末{nav_label}。",
                                       f"與未對沖基準相比，期末淨值差 {nav_delta:+,.2f}，"
                                       f"額外成交成本 {cost:+,.2f}（{archive['input']['currency']}）。"),
        "failure":HedgeGridObservation("coverage_gaps" if unavailable else "stress_dependency",
                                       f"{stress_summary}。若避險標的同時下跌，原有保護可能減弱。"
                                       f"{coverage if unavailable else ''}{plain_correlation}{plain_history}",
                                       f"{numeric_stress}（依序為未對沖／對沖）。"
                                       f"{coverage}{technical_correlation}情境採期末部位並凍結交易。"
                                       f"{stress_scope}{technical_history}"),
        "validation":HedgeGridObservation("one_holdout",f"兩種路徑比較使用相同的 {dates[2]} 個樣本外交易日。",
                                          f"樣本外期間 {dates[0]} 至 {dates[1]}，"
                                          "收盤訊號按下一收盤處理，使用相同原始資金與主標的費率。"),
        "limits":HedgeGridObservation("insufficient_general_evidence","目前沒有足夠證據支持對沖網格具普遍優勢。",
                                      "目前沒有足夠證據支持對沖網格具普遍優勢。單一標的配對及單一樣本外窗口"
                                      "仍須跨時期、跨情境與其他標的重新驗證。"),
    }


def request_hedge_grid_review(observations, key, model):
    evidence = {item:observation.tag for item,observation in observations.items()}
    prompt = (
        "這是歷史策略研究的已核對線索。依研究重要性排列七個項目，每項恰出現一次。"
        "只回傳 priority 列表。限於項目排序，勿填數字、投資建議、文字解說或證據之外的應答。\n"
        + json_bytes(evidence).decode("utf-8")
    )
    raw = generate_content_with_retry(prompt,key,response_schema=ORDER_SCHEMA,model_name=model,
                                      timeout_ms=25000,attempts=1,store_interaction=False)
    if not isinstance(raw,str) or len(raw.encode("utf-8")) > 1500:
        raise ValueError("AI 回覆超出有效格式。")
    response = json.loads(raw)
    priority = response.get("priority") if isinstance(response,dict) and set(response) == {"priority"} else None
    if (not isinstance(priority,list) or len(priority) != len(observations)
            or any(not isinstance(item,str) for item in priority) or set(priority) != set(observations)):
        raise ValueError("AI 回覆含未核對的解讀項目。")
    return tuple(priority)
