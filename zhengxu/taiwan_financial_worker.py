"""Archive the observed statements for one approved Taiwan issuer."""

import json
import os
import subprocess
from uuid import UUID

import requests

from .background_worker import report_tick, run_sql
from .taiwan_financials import SYMBOL, read_current_taiwan_financials


CLAIM = "SELECT gvi_financial_private.claim_taiwan_issuer();"
FINISH = "SELECT gvi_financial_private.finish_taiwan_issuer(:'symbol',:'lease'::uuid,NULLIF(:'rows','')::jsonb);"


def tick(execute=run_sql, read=read_current_taiwan_financials):
    raw = execute(CLAIM)
    if not raw:
        return None
    job = json.loads(raw)
    symbol = job["symbol"]
    if not SYMBOL.fullmatch(symbol):
        raise ValueError("Unknown scheduled financial issuer")
    lease = str(UUID(job["lease"]))
    try:
        statements = read(symbol)
        rows = [{
            "dataset":item.dataset,"year":item.year,"quarter":item.quarter,
            "table_date":item.table_date.isoformat(),"observed_at":item.observed_at.isoformat(),
            "fields":{key:format(value,"f") if value is not None else None for key,value in item.values},
        } for item in statements]
    except (OSError,ValueError,TypeError,KeyError,requests.RequestException):
        rows = []
    payload = json.dumps(rows,ensure_ascii=False,allow_nan=False) if rows else ""
    return execute(FINISH,(("symbol",symbol),("lease",lease),("rows",payload)))


def main():
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE")!="verify-full":
        return 1
    try:
        result = tick()
        if result not in (None,"saved","partial","unavailable","paused","stale"):
            raise ValueError("Unknown Taiwan financial worker outcome")
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        report_tick("failed", 0)
        print("臺灣財務資料未完成更新。")
        return 1
    if result == "saved":
        report_tick("succeeded", 1)
    elif result in ("partial", "unavailable"):
        report_tick("waiting_data", 0)
    else:
        report_tick("idle", 0)
    print(f"臺灣財務更新狀態 {result or 'idle'}")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
