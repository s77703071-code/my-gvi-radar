"""Produce completed market observations for opted-in radar subscribers."""

from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
import subprocess
from uuid import UUID

import yfinance as yf

from .background_worker import report_tick, run_sql
from .radar_daily import radar_reference, read_completed_daily_bars
from .radar_research import RADAR_VERSION
from .radar_scan import evaluate_radar_scan, scan_radar_symbol


CLAIM = "SELECT gvi_radar_watch_private.claim_symbol();"
RETRY = "SELECT gvi_radar_watch_private.finish_symbol(:'symbol',:'lease'::uuid,null,null,null,null);"
FINISH = """SELECT gvi_radar_watch_private.finish_symbol(
    :'symbol',:'lease'::uuid,:'day'::date,:'closed_at'::timestamptz,:'observed_at'::timestamptz,
    :'evidence'::jsonb,:'closes'::jsonb);"""


def utc_now():
    return datetime.now(timezone.utc)


def evidence_payload(result):
    payload = dict(zip(("gvi","momentum","fcf","peg"),result.evidence.values,strict=True))
    payload.update(version=RADAR_VERSION,source="Yahoo Finance 研究日線",sources=result.sources,
                   findings=[asdict(finding) for finding in result.evidence.findings])
    return json.dumps(payload,allow_nan=False)


def tick(execute=run_sql, provider=yf.Ticker, clock=utc_now):
    outcomes = []
    for _ in range(3):
        raw = execute(CLAIM)
        if not raw:
            break
        job = json.loads(raw)
        symbol,*_ = radar_reference(job["symbol"])
        arguments = (("symbol",symbol),("lease",str(UUID(job["lease"]))))
        try:
            company = provider(symbol)
            observation = read_completed_daily_bars(symbol,clock(),company)
        except Exception:
            # Market providers can raise their own network and symbol exceptions.
            outcome = execute(RETRY,arguments)
        else:
            chosen = (True,True,True)
            try:
                result = scan_radar_symbol(symbol,"1日",observation.history,company,chosen)
            except Exception:
                # Daily-bar signals still have independently verified inputs.
                result = evaluate_radar_scan(symbol,"1日",observation.history,{},None,chosen,info={})
            outcome = execute(FINISH,arguments+(
                ("day",observation.trading_day.isoformat()),
                ("closed_at",observation.closed_at.isoformat()),
                ("observed_at",clock().isoformat()),
                ("evidence",evidence_payload(result)),
                ("closes",json.dumps(observation.history["Close"].to_list(),allow_nan=False)),
            ))
        if outcome not in ("observed","already_observed","unavailable","paused","stale"):
            raise ValueError("Unexpected scheduler outcome")
        outcomes.append(outcome)
    return outcomes


def main():
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        return 1
    try:
        results = tick()
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
        report_tick("failed",0)
        print("三雷達背景掃描失敗。")
        return 1
    status = "waiting_data" if "unavailable" in results else "succeeded" if "observed" in results else "idle"
    report_tick(status,results.count("observed"))
    print(f"三雷達本批保存 {results.count('observed')} 筆，行情待補 {results.count('unavailable')} 筆。")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
