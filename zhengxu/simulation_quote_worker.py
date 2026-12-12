"""Load fresh official closes using the existing pilot publisher contract."""

import argparse
from datetime import date, datetime
from decimal import Decimal
from functools import partial
import os
import subprocess
from uuid import UUID
import json

import requests

from .background_worker import run_sql
from .foundation import feature_enabled
from .official_close import (
    OfficialClose, OfficialCloseMissing, PILOT_SOURCES, TAIPEI, fetch_official_close, fetch_taiwan_market_close,
)


INGEST = """
SELECT gvi_simulation_private.ingest_official_close(
    :'symbol', :'day'::date, :'price'::numeric, :'observed_at'::timestamptz
);
"""
CLAIM_QUOTE = "SELECT gvi_background_private.claim_quote_job();"
READ_SHARED = "SELECT gvi_market_close_private.read_simulation_taiwan_close(:'symbol', statement_timestamp());"
COMPLETE_QUOTE = """
SELECT gvi_background_private.complete_quote_job(
    :'job_id'::uuid, :'lease'::uuid, :'outcome', nullif(:'day','')::date,
    nullif(:'price','')::numeric, nullif(:'observed','')::timestamptz
);
"""


def read_shared_or_public_close(symbol, fallback, *, execute=run_sql):
    row = execute(READ_SHARED, (("symbol", symbol),))
    if not row:
        return fallback(symbol)
    close = json.loads(row)
    return OfficialClose(date.fromisoformat(close["trading_day"]), Decimal(close["price"]),
                         datetime.fromisoformat(close["observed_at"]))


def write_quote(symbol, quote):
    result = subprocess.run(
        ["psql", "--no-psqlrc", "--no-password", "--quiet", "--tuples-only", "--no-align",
         "-v", "ON_ERROR_STOP=1", "-v", f"symbol={symbol}",
         "-v", f"day={quote.trading_day.isoformat()}", "-v", f"price={quote.price:f}",
         "-v", f"observed_at={quote.retrieved_at.isoformat()}"],
        check=True, text=True, input=INGEST, capture_output=True, timeout=20,
    )
    return result.stdout.strip() == "t"


def refresh(symbols, read_close=fetch_official_close, store=write_quote):
    results = {}
    for symbol in symbols:
        try:
            quote = read_close(symbol)
            if quote.trading_day != datetime.now(TAIPEI).date():
                results[symbol] = "尚無當日正式收盤價"
                continue
            changed = store(symbol, quote)
            results[symbol] = "已更新" if changed else "已處理"
        except (requests.RequestException, ValueError, OSError, subprocess.SubprocessError):
            results[symbol] = "更新失敗"
    return results


def handle_quote_job(item, execute, read_close):
    symbol = item["symbol"]
    if symbol not in PILOT_SOURCES or item["kind"] != "official_close":
        raise ValueError("Unexpected quote job")
    job_id = str(UUID(item["id"]))
    lease = str(UUID(item["lease"]))
    expected = datetime.fromisoformat(item["slot"]).astimezone(TAIPEI).date()
    outcome, day, price, observed = "missing", "", "", ""
    if expected == datetime.now(TAIPEI).date():
        try:
            quote = read_close(symbol)
        except OfficialCloseMissing:
            pass
        except (requests.RequestException, ValueError, OSError):
            outcome = "unavailable"
        else:
            if quote.trading_day == expected:
                outcome, day = "observed", quote.trading_day.isoformat()
                price, observed = format(quote.price, "f"), quote.retrieved_at.isoformat()
    return execute(COMPLETE_QUOTE, (("job_id",job_id),("lease",lease),("outcome",outcome),
                                    ("day",day),("price",price),("observed",observed)))


def refresh_scheduled(limit, execute=run_sql, read_close=fetch_official_close):
    results = []
    for _ in range(limit):
        claimed = execute(CLAIM_QUOTE)
        if not claimed:
            break
        result = handle_quote_job(json.loads(claimed), execute, read_close)
        if result not in ("succeeded","failed","stale"):
            raise ValueError("Unexpected quote job result")
        results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description="更新常駐模擬使用的正式台股收盤價。")
    parser.add_argument("symbols", nargs="*")
    parser.add_argument("--background", action="store_true", help="領取排定的收盤價更新工作。")
    args = parser.parse_args()
    if (args.background and args.symbols) or (not args.background and (
            not args.symbols or any(symbol not in PILOT_SOURCES for symbol in args.symbols))):
        parser.error("請選擇 --background 或指定試行標的 " + "、".join(PILOT_SOURCES))
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        parser.error("請為獨立的行情工作帳號設定 PGHOST 與 PGSSLMODE=verify-full。")
    read_close = fetch_taiwan_market_close if feature_enabled("GVI_TAIWAN_MARKET_CLOSES") else fetch_official_close
    if args.background:
        if feature_enabled("GVI_SIMULATION_SHARED_CLOSES"):
            read_close = partial(read_shared_or_public_close, fallback=read_close)
        try:
            outcomes = refresh_scheduled(4, read_close=read_close)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            print("收盤價工作中斷，可由後續排程接續。")
            return 1
        print(f"本批處理 {len(outcomes)} 筆收盤價工作，{outcomes.count('failed')} 筆失敗。")
        return int("failed" in outcomes)
    results = refresh(dict.fromkeys(args.symbols), read_close=read_close)
    for symbol, outcome in results.items():
        print(symbol, outcome)
    return int(any(outcome == "更新失敗" for outcome in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
