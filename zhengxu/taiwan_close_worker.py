"""Publish the latest available dated snapshots with a restricted database login."""

import argparse
import json
import os
import subprocess

import requests

from .background_worker import run_sql
from .taiwan_closes import EXCHANGES, latest_reports


def publish_report(report, execute=run_sql):
    document = json.dumps({symbol: format(value, "f") for symbol, value in report.closes.items()}, ensure_ascii=True)
    # Encode the bulk values on stdin. This avoids OS command-line limits and keeps
    # provider content outside SQL syntax. Metadata is bound as psql literals.
    payload = document.encode("ascii").hex()
    query = (
        "SELECT gvi_market_close_private.ingest_taiwan(:'market', :'day'::date,"
        f" :'observed'::timestamptz, convert_from(decode('{payload}','hex'),'UTF8')::jsonb);"
    )
    return int(execute(query, (("market", report.market), ("day", report.trading_day.isoformat()),
                               ("observed", report.observed_at.isoformat()))))


def main():
    parser = argparse.ArgumentParser(description="更新正式台股公開收盤資料快取。")
    parser.add_argument("--market", choices=tuple(EXCHANGES), action="append")
    args = parser.parse_args()
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        parser.error("行情服務需要獨立資料庫帳號及完整的 TLS 驗證。")
    failed = False
    for market in dict.fromkeys(args.market or EXCHANGES):
        try:
            report = next((report for report in latest_reports(market) if report.closes), None)
            if report is None:
                print(f"{EXCHANGES[market]} · 尚無可發布收盤資料")
                continue
            updates = publish_report(report)
            print(f"{EXCHANGES[market]} · {report.trading_day} · {len(report.closes)} 檔 · {updates} 筆更新")
        except (requests.RequestException, ValueError, OSError, subprocess.SubprocessError):
            failed = True
            print(f"{EXCHANGES[market]} · 暫時無法更新，保留最後有效資料")
    if os.environ.get("GVI_COMPETITION_TAIWAN_CLOSE_SYNC") == "1":
        try:
            promoted = int(run_sql("SELECT gvi_market_close_private.sync_competition_taiwan_closes(100);"))
            print(f"競賽收盤同步 {promoted} 筆")
        except (ValueError, OSError, subprocess.SubprocessError):
            failed = True
            print("競賽收盤同步暫時無法完成，保留已驗證收盤價")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
