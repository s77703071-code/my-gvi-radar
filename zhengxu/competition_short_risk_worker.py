"""Advance only evidence-backed risk actions in virtual competition ledgers."""

import argparse
import os
import subprocess
from uuid import UUID

from .competition_short_closeout_worker import _psql


SCAN = """
select gvi_competition_private.run_live_short_risk(:'limit'::integer,nullif(:'cursor','')::uuid);
"""


def run_risk_work(limit, *, execute=_psql):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Invalid risk batch size")
    cursor = ""
    totals = {"reviewed":0,"awaiting":0,"executed":0,"queued":0,"deferred":0}
    for _ in range(4):
        page = execute(SCAN,{"limit":limit,"cursor":cursor})
        if not isinstance(page,dict):
            raise ValueError("Invalid short risk acknowledgement")
        checked,reviewed,awaiting,executed,queued = (page.get(key) for key in (
            "accounts_examined","accounts_reviewed","accounts_awaiting_evidence","covers_executed","covers_queued",
        ))
        if (any(type(value) is not int or value<0 for value in (checked,reviewed,awaiting,executed,queued))
                or checked>limit or reviewed+awaiting!=checked):
            raise ValueError("Invalid short risk count")
        totals["reviewed"] += reviewed
        totals["awaiting"] += awaiting
        totals["executed"] += executed
        totals["queued"] += queued
        continuation = page.get("next_after_account")
        if continuation is None:
            return totals
        next_cursor = str(UUID(continuation))
        if checked != limit or (cursor and next_cursor<=cursor):
            raise ValueError("Short risk cursor did not advance")
        cursor = next_cursor
    totals["deferred"] = 1
    return totals


def main():
    parser = argparse.ArgumentParser(description="查核模擬競賽空單風險與待回補。")
    parser.add_argument("--limit",type=int,default=25)
    args = parser.parse_args()
    if not 1 <= args.limit <= 50:
        parser.error("批次上限須為 1 至 50 個虛擬帳本。")
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        parser.error("請使用已核對憑證與專用角色的連線。")
    try:
        totals = run_risk_work(args.limit)
    except (OSError,ValueError,TypeError,subprocess.SubprocessError):
        print("模擬競賽風險查核暫時未完成。")
        return 1
    print(f"查核 {totals['reviewed']} 個帳本，待證據 {totals['awaiting']} 個，"
          f"新增待回補 {totals['queued']} 筆，已執行 {totals['executed']} 筆，續掃 {totals['deferred']}。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
