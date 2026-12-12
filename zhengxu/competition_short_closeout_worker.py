"""Coordinate confirmed contest expenses from the official Taiwan session record."""

import argparse
from base64 import b64encode
from datetime import date
import json
import os
import re
import subprocess
from uuid import UUID

from .twse_market_sessions import read_twse_market_sessions


CLAIM = "select gvi_competition_private.claim_short_closeouts(:'jobs'::integer);"
RUN_PAGE = """
select gvi_competition_private.run_short_closeout_page(
    :'event_id'::uuid,:'lease'::uuid,
    convert_from(decode(nullif(:'calendar',''),'base64'),'UTF8')::jsonb,
    :'page_size'::integer,nullif(:'cursor','')::uuid
);
"""
CLAIM_RUNNING = "select gvi_competition_private.claim_short_live_expenses(:'jobs'::integer);"
RUN_RUNNING_PAGE = RUN_PAGE.replace("run_short_closeout_page","run_short_live_expense_page")
PAGE_SIZE = 50
MAX_PAGES = 4


def _psql(statement, fields, *, run=subprocess.run):
    if any(not re.fullmatch(r"[a-z_]+",name) or not re.fullmatch(r"[A-Za-z0-9_+/=-]*",str(value))
           for name,value in fields.items()):
        raise ValueError("Invalid closeout parameter")
    assignments = "\n".join(f"\\set {name} '{value}'" for name,value in fields.items())
    command = ["psql","--no-psqlrc","--no-password","--quiet","--tuples-only","--no-align","-v","ON_ERROR_STOP=1"]
    result = run(command,input=assignments + "\n" + statement,text=True,check=True,capture_output=True,timeout=18)
    return json.loads(result.stdout)


def _job(record):
    if not isinstance(record,dict) or type(record.get("calendar_available")) is not bool:
        raise ValueError("Unexpected closeout job")
    try:
        first,last = (date.fromisoformat(record[field]) for field in ("first_day","last_day"))
        event_id,lease = (str(UUID(record[field])) for field in ("event_id","lease"))
    except (KeyError,TypeError,ValueError) as error:
        raise ValueError("Invalid closeout identity") from error
    if first > last:
        raise ValueError("Invalid closeout dates")
    return event_id,lease,first,last,record["calendar_available"]


def execute_short_closeouts(limit, *, running=False, execute=_psql, read_calendar=read_twse_market_sessions):
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("Invalid short closeout batch")
    claim,run_page = (CLAIM_RUNNING,RUN_RUNNING_PAGE) if running else (CLAIM,RUN_PAGE)
    jobs = execute(claim,{"jobs":limit})
    if not isinstance(jobs,list) or len(jobs) > limit:
        raise ValueError("Unexpected closeout job list")
    totals = {"events":len(jobs),"posted":0,"awaiting":0,"terminal":0,"source_failures":0,"deferred":0}
    for job in jobs:
        event,lease,first,last,sealed = _job(job)
        calendar = ""
        if not sealed:
            try:
                payload = read_calendar(first,last).database_payload()
                calendar = b64encode(json.dumps(payload,ensure_ascii=True,separators=(",",":")).encode()).decode()
            except (ValueError,TypeError):
                totals["source_failures"] += 1
                continue
        cursor = ""
        for _ in range(MAX_PAGES):
            page = execute(run_page,{"event_id":event,"lease":lease,"calendar":calendar,
                                     "page_size":PAGE_SIZE,"cursor":cursor})
            if not isinstance(page,dict):
                raise ValueError("Unexpected expense posting result")
            examined,posted,awaiting,terminal = (page.get(field) for field in (
                "accounts_examined","account_days_posted","account_days_awaiting_evidence","terminal_cases_resolved",
            ))
            if (any(type(value) is not int or value < 0 for value in (examined,posted,awaiting,terminal))
                    or examined > PAGE_SIZE or posted + awaiting != examined):
                raise ValueError("Inconsistent expense posting result")
            totals["posted"] += posted
            totals["awaiting"] += awaiting
            totals["terminal"] += terminal
            continuation = page.get("next_after_account")
            if continuation is None:
                break
            next_cursor = str(UUID(continuation))
            if examined != PAGE_SIZE or (cursor and next_cursor <= cursor):
                raise ValueError("Expense cursor did not advance")
            cursor,calendar = next_cursor,""
        else:
            totals["deferred"] += 1
    return totals


def main():
    parser = argparse.ArgumentParser(description="查核模擬競賽空單費用及已收盤交易日證據。")
    parser.add_argument("--limit",type=int,default=3)
    parser.add_argument("--running",action="store_true")
    args = parser.parse_args()
    if not 1 <= args.limit <= 10:
        parser.error("批次上限須為 1 至 10 場。")
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        parser.error("請使用核對憑證及專用資料庫角色的連線。")
    try:
        summary = execute_short_closeouts(args.limit,running=args.running)
    except (OSError,ValueError,TypeError,subprocess.SubprocessError):
        print("空單費用查核未能完成。")
        return 1
    print(f"檢查 {summary['events']} 場，列帳 {summary['posted']} 帳日，"
          f"待證據 {summary['awaiting']} 帳日，期末回補狀態更新 {summary['terminal']} 筆，"
          f"行情來源未就緒 {summary['source_failures']} 場，需再掃描 {summary['deferred']} 場。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
