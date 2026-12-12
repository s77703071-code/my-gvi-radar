"""Collect one approved issuer's filing-time SEC financial evidence."""

from base64 import b64encode
from datetime import datetime, timezone
import json
import os
import subprocess
from uuid import UUID

import requests

from .background_worker import report_tick, run_sql
from .edgar_financials import CONTACT, normalize_cik, read_company_financials


CLAIM = "SELECT gvi_financial_private.claim_issuer();"
RETRY = "SELECT gvi_financial_private.finish_issuer(:'cik',:'lease'::uuid,null,null);"


def utc_now():
    return datetime.now(timezone.utc)


def _records(facts):
    return [{
        "accession":fact.report.accession,"form":fact.report.form,
        "filing_date":fact.report.filing_date.isoformat(),"report_date":fact.report.report_date.isoformat(),
        "accepted_at":fact.report.accepted_at.isoformat(),"source":fact.report.source,
        "concept":fact.concept,"unit":fact.unit,
        "period_start":fact.start.isoformat() if fact.start else None,"period_end":fact.end.isoformat(),
        "amount":str(fact.value),
    } for fact in facts]


def tick(contact, execute=run_sql, read=read_company_financials, clock=utc_now):
    if not contact or not CONTACT.fullmatch(contact):
        raise ValueError("Unconfigured EDGAR public contact")
    raw = execute(CLAIM)
    if not raw:
        return None
    job = json.loads(raw)
    cik,lease = normalize_cik(job["cik"]),str(UUID(job["lease"]))
    arguments = (("cik",cik),("lease",lease))
    try:
        records = _records(read(cik,contact,observed_at=clock(),expected_symbol=job["symbol"]))
    except (OSError,ValueError,TypeError,KeyError,requests.RequestException):
        return execute(RETRY,arguments)
    if not records:
        return execute(RETRY,arguments)
    payload = json.dumps(records,separators=(",",":"),allow_nan=False).encode("utf-8")
    if len(payload)>3500000 or len(records)>10000:
        raise ValueError("Issuer evidence exceeds the atomic import limit")
    # Use an ASCII Base64 literal to carry the capped document through stdin.
    # Database identifiers, lease and timestamps are passed as psql variables.
    encoded = b64encode(payload).decode("ascii")
    statement = ("SELECT gvi_financial_private.finish_issuer(:'cik',:'lease'::uuid,:'observed_at'::timestamptz,"
                 f"convert_from(decode('{encoded}','base64'),'UTF8')::jsonb);")
    return execute(statement,arguments+(("observed_at",clock().isoformat()),))


def main():
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE")!="verify-full":
        return 1
    try:
        result = tick(os.environ.get("GVI_EDGAR_CONTACT","").strip())
        if result not in (None,"saved","unavailable","paused","stale"):
            raise ValueError("Unknown archive worker outcome")
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        report_tick("failed", 0)
        print("SEC 財務資料未完成更新。")
        return 1
    if result == "saved":
        report_tick("succeeded", 1)
    elif result == "unavailable":
        report_tick("waiting_data", 0)
    else:
        report_tick("idle", 0)
    print(f"SEC 財務更新狀態 {result or 'idle'}")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
