"""Build auditable, scope-limited competition review evidence."""

from dataclasses import dataclass
import json

from .asset_state import ledger_number


VERSION = "2"
RECOMMENDATIONS = {
    "pick_check":"把賽前選股條件逐檔與結算資料比對，保存不符合的案例。",
    "baseline":"用同期間、相同成本的基準補做比較。",
    "timing_review":"把進出場時點與當時可用資料按交易順序並列。",
    "drawdown_review":"定位最大回撤所在區間，再核對當時持倉及風險設定。",
    "cost_review":"逐筆拆解手續費、稅費及滑價，核算換手對結果的影響。",
    "borrow_review":"把借券賣出、買回、借券費與股利補償按賽規逐項核對。",
    "ai_review":"核對 AI 失敗及拒絕紀錄，檢查人工核准和規則範圍。",
    "decision_log":"把事前估計、事後結果與下一次要檢查的規則分開紀錄。",
}
SCHEMA = {
    "type":"object","properties":{
        "review":{"type":"array","items":{"type":"string","enum":list(RECOMMENDATIONS)}},
    },"required":["review"],"additionalProperties":False,
}


@dataclass(frozen=True)
class RecapInput:
    facts: tuple
    selected: tuple
    allowed: tuple


def prepare_recap(evidence):
    if not isinstance(evidence,dict) or evidence.get("status")!="ready":
        raise ValueError("本場可用的個人結算證據尚未齊備。")
    result, trades, ai = evidence["scoring_result"], evidence["trades"], evidence["ai_jobs"]
    short = evidence.get("short_trades")
    scored = result.get("status")=="scored"
    allowed = ["decision_log"]
    facts = []
    if evidence["kind"]=="stock_pick":
        selected = result.get("marks",[])
        picks = sorted({item["symbol"] for mark in selected for item in mark.get("quotes",[])
                        if isinstance(item,dict) and isinstance(item.get("symbol"),str)})
        facts.append(("選股分析", "、".join(picks) if picks else "沒有可核對的已提交標的"))
        if picks:
            allowed.append("pick_check")
    else:
        picks = sorted(set(trades.get("symbols",[])) | set(short.get("symbols",[]) if short else ()))
        facts.append(("選股分析","、".join(picks) if picks else "本場無可核對的成交標的"))
        if picks:
            allowed.append("pick_check")
    values = {}
    for label,key in (("策略適用性","return_pct"),("風控分析","max_drawdown_pct"),("交易成本","cost_pct")):
        value = ledger_number(result.get(key)) if scored else None
        values[key] = str(value) if value is not None else None
        facts.append((label, f"{value:.2f}%" if value is not None else "缺少可核對的結算值"))
    if scored:
        allowed.append("baseline")
    if trades["total"] or (short and (short["shorts"] or short["covers"])):
        allowed.extend(("timing_review","cost_review"))
    short_counts = None
    if short:
        short_counts = {name:short[name] for name in ("shorts","covers","forced_covers")}
        if (any(type(count) is not int or count<0 for count in short_counts.values())
                or short_counts["forced_covers"]>short_counts["covers"]):
            raise ValueError("空單成交筆數無法核對。")
        costs = [(label,ledger_number(short[name])) for label,name in (
            ("成交手續費及稅","turnover_cost"),("借券費","borrow_fees"),("現金股利補償","cash_compensation"))]
        if any(value is None or value<0 for _,value in costs):
            raise ValueError("空單成本無法核對。")
        facts.append(("模擬空單",f"借券賣出 {short['shorts']} 筆，買回 {short['covers']} 筆，"
                      f"其中強制買回 {short['forced_covers']} 筆。"))
        facts.append(("空單已列帳成本","、".join(f"{label} NT$ {value:,.4f}" for label,value in costs)))
        if short["shorts"] or short["covers"]:
            allowed.append("borrow_review")
    if ledger_number(values["max_drawdown_pct"]):
        allowed.append("drawdown_review")
    if ai["total"]:
        allowed.append("ai_review")
    completed_label = "已提交名單" if evidence["kind"]=="stock_pick" else "已成交"
    facts.extend((
        ("進出場分析",f"買進 {trades['buys']} 筆，賣出 {trades['sells']} 筆。"
         f"首筆 {trades['first_at'] or '未記錄'}，末筆 {trades['last_at'] or '未記錄'}。"),
        ("AI 執行問題",f"工作 {ai['total']} 筆，{completed_label} {ai['executed']} 筆，規則拒絕 {ai['rejected']} 筆，"
         f"最新狀態為來源失敗 {ai['provider_failures']} 筆。"),
        ("心理與紀律分析","可核對是否保留當時決策紀錄。成交和排名無法判定參賽者的心理狀態。"),
    ))
    payload = (evidence["kind"],values,trades["buys"],trades["sells"],ai["total"],ai["rejected"],ai["provider_failures"],
               short_counts)
    return RecapInput(tuple(facts),payload,tuple(allowed))


def generate_recap(inputs, generate):
    kind, metrics, buys, sells, ai_count, rejected, failed, short_counts = inputs.selected
    payload = {
        "kind":kind,"percentage_metrics":metrics,"buy_count":buys,"sell_count":sells,
        "ai_work_count":ai_count,"ai_rejections":rejected,"ai_provider_failures":failed,
        "allowed":{key:RECOMMENDATIONS[key] for key in inputs.allowed},
    }
    if short_counts is not None:
        payload["virtual_short_counts"] = short_counts
    prompt = (
        "根據提供的匿名競賽摘要，在 allowed 的欄位名稱中選一至三個檢討方向。"
        "僅輸出 JSON review 陣列，不要添加數字、投資指令或推測個人心態。"
        "\n" + json.dumps(payload,ensure_ascii=False)
    )
    raw = generate(prompt,SCHEMA)
    if not isinstance(raw,str) or len(raw)>1024:
        raise ValueError("AI 回覆格式不符。")
    result = json.loads(raw)
    if not isinstance(result,dict) or result.keys()!={"review"}:
        raise ValueError("AI 回覆格式不符。")
    selected = result["review"]
    if (not isinstance(selected,list) or not 1<=len(selected)<=3
            or any(not isinstance(key,str) or key not in inputs.allowed for key in selected)
            or len(set(selected))!=len(selected)):
        raise ValueError("AI 檢討方向缺少可核對的證據。")
    return tuple(selected)
