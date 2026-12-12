"""Run one queued Gemini review of a verified public closing price."""

import json
import os
import re
import subprocess
from uuid import UUID

from local_ai_runner import CHECKS, MAX_PACKET, OUTPUT_SCHEMA, make_task, packet_bytes, validate_checks, validate_task

from .background_worker import report_tick, run_sql
from .research_ai import generate_content_with_retry


MODEL = re.compile(r"gemini-[A-Za-z0-9._-]{1,65}")
CLAIM = "SELECT gvi_research_ai_private.claim();"
FINISH = """SELECT gvi_research_ai_private.finish(
    :'job'::uuid,:'lease'::uuid,:'state',NULLIF(:'result','')::jsonb);"""


def review_quote(quote, model, key, generate=generate_content_with_retry):
    provider_schema = {
        **OUTPUT_SCHEMA,
        "properties": {"checks": {"type":"array","items":{"type":"string","enum":list(CHECKS)}}},
    }
    prompt = ("依此公開收盤行情排列 2 至 3 個待查證項目，只回傳 checks。\n"
              + "。".join(f"{item}={label}" for item,label in CHECKS.items())+"\n"
              + packet_bytes(quote).decode("utf-8"))
    response = generate(prompt,key,response_schema=provider_schema,model_name=model,
                        timeout_ms=25000,attempts=1,store_interaction=False)
    if not isinstance(response,str) or len(response.encode("utf-8"))>MAX_PACKET:
        raise ValueError("Unexpected review response")
    return {"model":model,"checks":validate_checks(json.loads(response))}


def tick(key, model, execute=run_sql, generate=generate_content_with_retry):
    if not key or not MODEL.fullmatch(model):
        raise ValueError("Background Gemini model and key are required")
    raw = execute(CLAIM)
    if not raw:
        return None
    entry = json.loads(raw)
    job, lease = str(UUID(entry["job_id"])), str(UUID(entry["lease"]))
    result = ""
    try:
        if set(entry)!={"job_id","lease","quote"}:
            raise ValueError("Unexpected queued research payload")
        quote = validate_task(make_task(job,entry["quote"]))["quote"]
        result = packet_bytes(review_quote(quote,model,key,generate)).decode("utf-8")
    except (ValueError,TypeError,KeyError,RecursionError):
        state = "failed"
    except Exception as error:
        code = getattr(error,"code",None)
        state = "retry" if code in (408,429,500,502,503,504) or isinstance(error,(TimeoutError,ConnectionError)) else "failed"
    else:
        state = "completed"
    return execute(FINISH,(("job",job),("lease",lease),("state",state),("result",result)))


def main():
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE")!="verify-full":
        return 1
    try:
        result = tick(os.environ.get("GVI_BACKGROUND_GEMINI_API_KEY","").strip(),
                      os.environ.get("GVI_BACKGROUND_GEMINI_MODEL","").strip())
        if result not in (None,"completed","queued","failed","paused","stale"):
            raise ValueError("Unknown queue outcome")
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
        report_tick("failed",0)
        print("Gemini 背景解讀工作未執行完成。")
        return 1
    status = {"completed":"succeeded","queued":"waiting_data","failed":"failed"}.get(result,"idle")
    report_tick(status,int(result=="completed"))
    print(f"Gemini 背景解讀工作狀態 {result or 'idle'}")
    return int(result=="failed")


if __name__=="__main__":
    raise SystemExit(main())
