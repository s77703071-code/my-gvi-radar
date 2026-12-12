"""Rerun one sealed strategy in a bounded child process without live quotes."""

import json
import os
import subprocess
import sys
from uuid import UUID

from .background_worker import report_tick, run_sql


CLAIM = "SELECT gvi_backtest_private.claim();"
FINISH = "SELECT gvi_backtest_private.finish(:'job'::uuid,:'lease'::uuid,:'outcome');"
VERDICTS = {"matched", "different", "invalid_evidence"}


def evaluate(evidence):
    from .research_strategy_evidence import verify_saved_strategy

    try:
        symbol = evidence["input"]["symbol"]
        if not isinstance(symbol, str) or not symbol or len(symbol) > 30:
            return "invalid_evidence"
        return "matched" if verify_saved_strategy(evidence, symbol) else "different"
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return "invalid_evidence"


def run_check(evidence):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "zhengxu.backtest_worker", "--evaluate"],
            input=json.dumps(evidence, ensure_ascii=False, allow_nan=False),
            capture_output=True, text=True, encoding="utf-8", check=False, timeout=45,
            env={name: value for name, value in os.environ.items() if not name.startswith("PG")},
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    outcome = result.stdout.strip()
    if result.returncode or outcome not in VERDICTS:
        return "worker_error"
    return outcome


def tick(execute=run_sql, check_evidence=run_check):
    data = execute(CLAIM)
    if not data:
        return "idle"
    claim = json.loads(data)
    job = str(UUID(claim["job"]))
    lease = str(UUID(claim["lease"]))
    try:
        outcome = check_evidence(claim["evidence"])
    except (OSError, ValueError, subprocess.SubprocessError):
        outcome = "worker_error"
    finished = execute(FINISH, (("job", job), ("lease", lease), ("outcome", outcome)))
    return outcome if finished == "t" else "stale"


def main():
    if sys.argv[1:] == ["--evaluate"]:
        evidence = json.load(sys.stdin)
        print(evaluate(evidence))
        return 0
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        return 1
    try:
        status = tick()
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        report_tick("failed", 0)
        print("背景回測未完成，請查看資料庫與排程狀態。")
        return 1
    if status in ("matched", "different"):
        report_tick("succeeded", 1)
    elif status in ("invalid_evidence", "worker_error", "timeout"):
        report_tick("failed", 1)
    else:
        report_tick("idle", 0)
    print(f"背景回測狀態 {status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
