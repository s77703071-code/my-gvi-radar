"""Run a bounded batch of virtual competition AI jobs from a server process."""

import argparse
import json
import os
import subprocess


DECISION_SCHEMA = {
    "type": "object", "properties": {
        "action": {"type": "string", "enum": ["buy", "sell", "hold"]},
        "shares": {"type": "integer"},
    }, "required": ["action", "shares"], "additionalProperties": False,
}
CLAIM = "SELECT gvi_competition_private.claim_ai_jobs(1)::text;"
CLAIM_SHORT = "SELECT gvi_competition_private.claim_ai_with_short(1)::text;"
FINISH = """
SELECT gvi_competition_private.finish_ai_job(
    :'job'::uuid, :'lease'::uuid, :'model', NULLIF(:'action',''), NULLIF(:'shares','')::integer,
    :'failed'::boolean
);
"""
FINISH_SHORT = FINISH.replace("finish_ai_job", "finish_ai_with_short")
CLAIM_PICK = "SELECT gvi_competition_private.claim_pick_ai()::text;"
FINISH_PICK = """
SELECT gvi_competition_private.finish_pick_ai(
    :'job'::uuid, :'lease'::uuid, :'model', array(select jsonb_array_elements_text(:'symbols'::jsonb)),
    :'failed'::boolean
);
"""


def _psql(command, bindings=None):
    args = ["psql", "--no-psqlrc", "--no-password", "--quiet", "--tuples-only", "--no-align", "-v", "ON_ERROR_STOP=1"]
    for key, value in (bindings or {}).items():
        args.extend(("-v", f"{key}={value}"))
    result = subprocess.run(args, input=command, text=True, encoding="utf-8",
                            check=True, capture_output=True, timeout=30)
    return result.stdout.strip()


def _decide(client, job):
    keys = ("symbol", "trading_day", "price", "source", "observed_at")
    public_quote = {key: job["evidence"][key] for key in keys}
    history = job["evidence"]["history"]
    if not history:
        return "hold", 0
    public_quote["history"] = [
        {key: item[key] for key in ("trading_day", "price", "source")} for item in history
    ]
    limit = job["max_order_shares"]
    short_actions = job.get("short_actions",[])
    if (not isinstance(short_actions,list) or any(action not in ("short","cover") for action in short_actions)
            or len(short_actions)!=len(set(short_actions))):
        raise ValueError("Unknown virtual short authorization")
    actions = [*DECISION_SCHEMA["properties"]["action"]["enum"],*short_actions]
    schema = {**DECISION_SCHEMA,"properties":{**DECISION_SCHEMA["properties"],
                                             "action":{"type":"string","enum":actions}}}
    prompt = (
        "你正在執行虛擬交易競賽的決策測試。只可使用下列已驗證的公開收盤資料。"
        "沒有足夠證據時選 hold，股數為 0。買進或賣出只能填 1 至單筆股數上限內的整數。"
        f"輸出只包含 action 與 shares。單筆股數上限 {limit}。"
        + ("模擬借券賣出用 short，買回用 cover，依已開放動作選擇，股數必須是整張 1,000 股的倍數。"
           if short_actions else "")
        + f"可用動作 {', '.join(actions)}。"
        + f"公開收盤資料 {json.dumps(public_quote, ensure_ascii=False)}"
    )
    result = client.interactions.create(
        model=job["model"], input=prompt,
        response_format={"type": "text", "mime_type": "application/json", "schema": schema},
        store=False,
    )
    decision = json.loads(result.output_text)
    if not isinstance(decision, dict) or decision.keys() != {"action", "shares"}:
        raise ValueError("Unexpected model response shape")
    action, shares = decision["action"], decision["shares"]
    if action not in actions or type(shares) is not int:
        raise ValueError("Unexpected model decision")
    if not (shares == 0 if action == "hold" else 1 <= shares <= limit):
        raise ValueError("Model quantity exceeds contest rules")
    if action in short_actions and shares%1000!=0:
        raise ValueError("Virtual short decisions require complete lots")
    return action, shares


def process_batch(client, allowed_models, limit):
    results = []
    short_enabled = os.environ.get("GVI_COMPETITION_SHORT_AI")=="1"
    claim, finish = (CLAIM_SHORT,FINISH_SHORT) if short_enabled else (CLAIM,FINISH)
    for _ in range(limit):
        jobs = json.loads(_psql(claim))
        if not jobs:
            break
        job = jobs[0]
        failed = False
        try:
            if job["model"] not in allowed_models:
                raise ValueError("Model not enabled for this worker")
            action, shares = _decide(client, job)
        except Exception:
            action, shares, failed = "", "", True
        result = _psql(finish, {"job": job["id"], "lease": job["lease_token"], "model": job["model"],
                                "action": action, "shares": shares, "failed": str(failed).lower()})
        results.append(result)
    return results


def _decide_picks(client,job):
    evidence = [{"symbol":item["symbol"],
                 "closes":[{field:quote[field] for field in ("trading_day","price","source")}
                           for quote in item["closes"]]}
                for item in job["evidence"] if len(item["closes"])>=2]
    allowed = {item["symbol"] for item in evidence}
    count = job["selection_count"]
    if not 0<count<=len(allowed):
        raise ValueError("Not enough verified pick evidence")
    schema = {"type":"object","properties":{"symbols":{"type":"array","items":{"type":"string","enum":sorted(allowed)}}},
              "required":["symbols"],"additionalProperties":False}
    prompt = (
        f"這是虛擬選股競賽，從下列截止前可得的公開收盤資料選 {count} 檔不同標的。"
        "只輸出 symbols 陣列，不可使用其他資料。"
        "\n"+json.dumps(evidence,ensure_ascii=False)
    )
    result = client.interactions.create(
        model=job["model"],input=prompt,response_format={"type":"text","mime_type":"application/json","schema":schema},
    )
    response = json.loads(result.output_text)
    if not isinstance(response,dict) or response.keys()!={"symbols"}:
        raise ValueError("Unexpected pick response")
    symbols = response["symbols"]
    if (not isinstance(symbols,list) or len(symbols)!=count
            or any(not isinstance(symbol,str) or symbol not in allowed for symbol in symbols)
            or len(set(symbols))!=count):
        raise ValueError("Unsupported symbols in model response")
    return symbols


def process_pick_batch(client,allowed_models,limit):
    results = []
    for _ in range(limit):
        claimed = _psql(CLAIM_PICK)
        if not claimed:
            break
        job = json.loads(claimed)
        failed = False
        try:
            if job["model"] not in allowed_models:
                raise ValueError("Model not enabled")
            symbols = _decide_picks(client,job)
        except Exception:
            symbols,failed = [],True
        result = _psql(FINISH_PICK,{"job":job["id"],"lease":job["lease"],"model":job["model"],
                                   "symbols":json.dumps(symbols),"failed":str(failed).lower()})
        results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description="處理競賽伺服器端 AI 背景工作。")
    parser.add_argument("--batch-limit", type=int, default=10)
    parser.add_argument("--stock-picks",action="store_true",help="處理選股競賽的背景工作。")
    args = parser.parse_args()
    if not 1 <= args.batch_limit <= 25:
        parser.error("每批上限須為 1 至 25 筆。")
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        parser.error("請為競賽 AI 工作帳號設定 PGHOST 與 PGSSLMODE=verify-full。")
    key = os.environ.get("GEMINI_API_KEY")
    models = set(os.environ.get("GVI_COMPETITION_GEMINI_MODELS", "").split())
    if not key or not models:
        parser.error("請設定背景服務的 Gemini 金鑰與核准模型。")
    from google import genai

    try:
        with genai.Client(api_key=key, http_options={"timeout": 30000, "retry_options": {"attempts": 1}}) as client:
            process = process_pick_batch if args.stock_picks else process_batch
            statuses = process(client, models, args.batch_limit)
    except (OSError, ValueError, subprocess.SubprocessError):
        print("競賽 AI 背景工作執行失敗。")
        return 1
    print(f"本批處理 {len(statuses)} 筆 AI 工作。")
    return int("failed" in statuses)


if __name__ == "__main__":
    raise SystemExit(main())
