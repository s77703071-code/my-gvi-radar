"""Constrain AI exploration to classifications justified by the scanned evidence."""

import json

from .asset_state import ledger_number
from .radars import RADAR_THRESHOLDS


ALL_LABELS = ("完全符合條件","接近符合條件","正在形成機會","值得觀察","不適合","資料不足")
SCHEMA = {
    "type":"object",
    "properties":{
        "label":{"type":"string","enum":list(ALL_LABELS)},
        "evidence":{"type":"array","items":{"type":"string"}},
    },
    "required":["label","evidence"],
    "additionalProperties":False,
}


def _factor_gaps(evidence):
    relative = {name:ledger_number(value) for name,value in RADAR_THRESHOLDS.items()}
    gvi, momentum, fcf, peg = (ledger_number(value) for value in evidence.values)
    return (
        None if gvi is None else max(0,1-gvi/relative["gvi"]),
        None if momentum is None else max(0,1-momentum/relative["momentum"]),
        None if fcf is None or peg is None else max(0,1-fcf/relative["fcf"],peg/relative["peg"]-1),
    )


def _allowed_labels(evidence,tolerance):
    allowed = []
    selected = [gap for gap,chosen in zip(_factor_gaps(evidence),evidence.chosen,strict=True) if chosen]
    if not selected or any(gap is None for gap in selected) or evidence.dates == "待核對":
        return ("資料不足",)
    if not any(selected) and not evidence.findings:
        allowed.append("完全符合條件")
    if any(selected) and max(selected)*100 <= tolerance:
        allowed.append("接近符合條件")
        if (evidence.chosen[1] and evidence.checks[1] == "未達條件"
                and all(not enabled or outcome == "達條件"
                        for index,(enabled,outcome) in enumerate(zip(evidence.chosen,evidence.checks,strict=True))
                        if index != 1)
                and evidence.previous_momentum is not None and evidence.values[1] > evidence.previous_momentum):
            allowed.append("正在形成機會")
    allowed.append("值得觀察")
    if any(selected) or any(item.category == "風險提醒" for item in evidence.findings):
        allowed.append("不適合")
    return tuple(allowed)


def explore_radar(evidence,tolerance_pct,generate):
    tolerance = ledger_number(tolerance_pct)
    if tolerance is None or not 0 <= tolerance <= 10:
        raise ValueError("解讀容許差距須介於 0% 至 10%。")
    labels = _allowed_labels(evidence,tolerance)
    if labels == ("資料不足",):
        return "資料不足"
    facts = {
        key: {"value":value,"limit":RADAR_THRESHOLDS[key]}
        for key,value in zip(("gvi","momentum","fcf","peg"),evidence.values,strict=True)
        if value is not None
    }
    if evidence.previous_momentum is not None:
        facts["previous_momentum"] = {"value":evidence.previous_momentum}
    data = {"symbol":evidence.symbol,"as_of":evidence.dates,"timeframe":evidence.timeframe,
            "rules_used":evidence.chosen,"factors":facts,"screening_decision":evidence.decision,
            "risk_findings":[{"category":item.category,"reason":item.reason} for item in evidence.findings],
            "permitted_labels":labels}
    prompt = (
        "只根據以下公開掃描資料分類，不要提供買賣建議、其他數字或自由文字。"
        "僅在 permitted_labels 中選一標籤，並在 evidence 回傳支持判斷的 factors 欄位名稱。"
        "\n" + json.dumps(data,ensure_ascii=False,allow_nan=False)
    )
    raw = generate(prompt,SCHEMA)
    if not isinstance(raw,str) or len(raw)>1024:
        raise ValueError("AI 回傳格式無法核對。")
    result = json.loads(raw)
    if not isinstance(result,dict) or result.keys() != {"label","evidence"}:
        raise ValueError("AI 回傳格式無法核對。")
    ids = result["evidence"]
    if (result["label"] not in labels or not isinstance(ids,list) or not ids
            or any(not isinstance(item,str) or item not in facts for item in ids)
            or (result["label"] == "正在形成機會" and not {"momentum","previous_momentum"}.issubset(ids))):
        raise ValueError("AI 標籤或引用未通過原規則的核對。")
    factor_ids = (("gvi",),("momentum",),("fcf","peg"))
    required_ids = {key for chosen,outcome,keys in zip(evidence.chosen,evidence.checks,factor_ids,strict=True)
                    if chosen and (result["label"] == "完全符合條件" or
                        (result["label"] == "接近符合條件" and outcome == "未達條件")) for key in keys}
    if not required_ids.issubset(ids):
        raise ValueError("AI 未引用分類所需的因子。")
    return result["label"]
