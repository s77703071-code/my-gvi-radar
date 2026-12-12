"""Run one server-side competition lifecycle scan."""

import argparse
import os
import subprocess


SCAN = "SELECT gvi_competition_private.advance_due(:'batch_limit'::integer);"


def scan_due_events(batch_limit):
    result = subprocess.run(
        ["psql", "--no-psqlrc", "--no-password", "--quiet", "--tuples-only", "--no-align",
         "-v", "ON_ERROR_STOP=1", "-v", f"batch_limit={batch_limit}"],
        input=SCAN, text=True, check=True, capture_output=True, timeout=60,
    )
    count = int(result.stdout.strip())
    if not 0 <= count <= batch_limit:
        raise ValueError("Unexpected competition scheduler result")
    return count


def main():
    parser = argparse.ArgumentParser(description="處理到期的模擬競賽賽程。")
    parser.add_argument("--batch-limit", type=int, default=25)
    args = parser.parse_args()
    if not 1 <= args.batch_limit <= 100:
        parser.error("批次處理上限須為 1 至 100 場。")
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        parser.error("請為賽程工作帳號設定 PGHOST 與 PGSSLMODE=verify-full。")
    try:
        count = scan_due_events(args.batch_limit)
    except (OSError, ValueError, subprocess.SubprocessError):
        print("賽程掃描失敗。")
        return 1
    print(f"本批已處理 {count} 場。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
