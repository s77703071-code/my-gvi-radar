"""Publish official closing marks for the licensed worker's configured symbols."""

import argparse
from datetime import datetime, timezone
import os
import subprocess

import requests

from .background_worker import run_sql
from .us_closes import MassiveCloseClient, UsCloseMissing, configured_key, normalize_symbol, recent_sessions


INGEST = """
SELECT gvi_market_close_private.ingest_us(:'symbol',:'day'::date,:'market',:'price'::numeric,
    :'sip'::bigint,:'close_at'::timestamptz,:'observed'::timestamptz);
"""


def publish(quote, close_at, execute=run_sql):
    return execute(INGEST,(("symbol",quote.symbol),("day",quote.trading_day.isoformat()),
                           ("market",quote.market),("price",format(quote.price,"f")),("sip",str(quote.sip_ns)),
                           ("close_at",close_at.isoformat()),("observed",quote.retrieved_at.isoformat()))) == "t"


def main():
    parser = argparse.ArgumentParser(description="更新已授權標的的 Nasdaq 與 NYSE 正式收盤價。")
    parser.add_argument("symbols", nargs="+")
    args = parser.parse_args()
    try:
        symbols = dict.fromkeys(normalize_symbol(item) for item in args.symbols)
    except ValueError:
        parser.error("請輸入有效的美股代碼。")
    if len(symbols)>30:
        parser.error("每批最多 30 檔。")
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full" or not configured_key():
        parser.error("請設定具授權的資料來源、獨立行情帳號及完整 TLS 驗證。")
    now = datetime.now(timezone.utc)
    sessions = recent_sessions(now)
    if not sessions:
        print("尚未取得可用的最近交易日。")
        return 1
    client = MassiveCloseClient(configured_key())
    failed = False
    for symbol in symbols:
        try:
            quote = client.read_session(symbol,now,sessions[0])
            changed = publish(quote,sessions[0][1])
            print(f"{symbol} · {quote.trading_day} · {'已保存' if changed else '已存在'}")
        except UsCloseMissing:
            print(f"{symbol} · 尚待有效正式標記")
        except (ValueError, OSError, requests.RequestException, subprocess.SubprocessError):
            failed = True
            print(f"{symbol} · 無法更新，保留最後有效資料")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
