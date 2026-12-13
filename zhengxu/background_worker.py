"""Run an independent tick for the scheduled database tasks."""

import argparse
import json
import os
import subprocess
from uuid import UUID


ENQUEUE = "SELECT gvi_background_private.enqueue_due();"
CLAIM = "SELECT gvi_background_private.claim_job();"
RUN = "SELECT gvi_background_private.run_job(:'job_id'::uuid, :'lease'::uuid);"


def run_sql(query, variables=()):
    arguments = ["psql", "--no-psqlrc", "--no-password", "--quiet", "--tuples-only", "--no-align",
                 "-v", "ON_ERROR_STOP=1"]
    for name, value in variables:
        arguments.extend(("-v", f"{name}={value}"))
    result = subprocess.run(
        arguments, input="SET statement_timeout='50s';\nSET lock_timeout='5s';\n" + query,
        text=True, encoding="utf-8", check=True, capture_output=True, timeout=60,
    )
    return result.stdout.strip()


def report_tick(status, items):
    if os.environ.get("GVI_WORKER_TELEMETRY")!="1":
        return
    try:
        run_sql("SELECT gvi_worker_telemetry_private.record_tick(:'status',:'items'::integer);",
                (("status",status),("items",items)))
    except (OSError,ValueError,subprocess.SubprocessError):
        print("本次背景狀態未能送達系統監控。")


def tick(limit, execute=run_sql):
    execute(ENQUEUE)
    results = []
    for _ in range(limit):
        claim = execute(CLAIM)
        if not claim:
            break
        item = json.loads(claim)
        job_id, lease = str(UUID(item["id"])), str(UUID(item["lease"]))
        result = execute(RUN, (("job_id",job_id),("lease",lease)))
        if result not in ("succeeded","failed","timed_out","stale"):
            raise ValueError("Unknown job outcome")
        results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description="處理已到期的背景工作。")
    parser.add_argument("--limit", type=int, choices=range(1,11), default=4)
    args = parser.parse_args()
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        parser.error("背景工作須設定 PGHOST 與 PGSSLMODE=verify-full。")
    try:
        results = tick(args.limit)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("背景工作執行中斷，逾時的工作會在下次執行時復原。")
        return 1
    print(f"本批結束，成功 {results.count('succeeded')} 筆，失敗或逾時 "
          f"{results.count('failed') + results.count('timed_out')} 筆，失去租約 {results.count('stale')} 筆。")
    return int(any(result in ("failed","timed_out") for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
