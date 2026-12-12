"""Evaluate a bounded batch of opt-in portfolio risk subscriptions."""

import os
import subprocess

from .background_worker import report_tick, run_sql


def main():
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        return 1
    try:
        checked = int(run_sql("SELECT gvi_portfolio_risk_private.evaluate_batch(100);"))
        if not 0 <= checked <= 100:
            raise ValueError("The checked count is outside the configured limit")
    except (OSError, ValueError, subprocess.SubprocessError):
        report_tick("failed",0)
        print("雲端投資組合風控查核失敗。")
        return 1
    report_tick("succeeded" if checked else "idle",checked)
    print(f"雲端投資組合風控本批查核 {checked} 筆。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
