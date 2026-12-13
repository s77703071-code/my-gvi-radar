"""Recheck saved hedge studies, using new completed sessions only."""

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
import json
import os
import subprocess
import sys
from time import monotonic
from uuid import UUID

import exchange_calendars as calendars
import pandas as pd

from .background_worker import run_sql
from .asset_state import ledger_number
from .hedge_grid_evidence import (HedgeArchiveReplayError, HedgeHistoryRevision, NoNewHedgeSession,
                                  extend_hedge_grid_archive)
from .hedge_grid_history import HedgeGridHistoryUnavailable
from .hedge_grid_history_codec import hedge_archive_byte_limit
from .hedge_grid_study import STRATEGIES, meets_inverse_correlation
from .research_strategy_evidence import json_bytes


CLAIM = "SELECT gvi_hedge_grid_watch_private.claim();"
MARKET_ZONES = {"XNYS":"America/New_York","XTAI":"Asia/Taipei"}
MAX_WATCHES_PER_RUN = 4
# The launcher stops after seven minutes. Leave the database's five-minute
# lease window available to a check started near the end of this interval.
CLAIM_WINDOW_SECONDS = 120


def completed_end(exchange, now):
    today = now.tz_convert(MARKET_ZONES[exchange]).date()
    calendar = calendars.get_calendar(exchange,start=today-timedelta(days=16),end=today+timedelta(days=2))
    schedule = calendar.schedule.loc[:str(today)]
    dates = schedule.index[schedule["close"]<=now]
    return dates[-1].date() if len(dates) else None


def correlation_alerts(marks, original_day, threshold):
    previous = None
    alerts = []
    for mark in marks:
        day = mark.session.date()
        if day < original_day:
            continue
        correlation = Decimal(str(mark.correlation)) if mark.correlation is not None else None
        if correlation is None or not correlation.is_finite() or not -1 <= correlation <= 1:
            previous = None
            continue
        inverse = meets_inverse_correlation(correlation, threshold)
        if (day > original_day and previous is not None and previous[2] and not inverse
                and mark.decision_as_of is not None and mark.decision_as_of.date() == previous[0]):
            alerts.append({"trading_day":day.isoformat(),"previous_day":previous[0].isoformat(),
                           "decision_day":mark.decision_as_of.date().isoformat(),
                           "correlation":str(correlation),"previous_correlation":str(previous[1])})
        previous = (day,correlation,inverse)
    return alerts


def evaluate(archive, *, now=None, calendar_end=completed_end, extend=extend_hedge_grid_archive):
    inputs = archive["input"]
    start, last = map(date.fromisoformat,(inputs["dates"][0],inputs["dates"][-1]))
    limit = start + timedelta(days=1850)
    if last>=limit:
        return "limit_reached",None,[]
    candidate = calendar_end(inputs["exchange"],now if now is not None else pd.Timestamp.now(tz="UTC"))
    if candidate is None:
        print("hedge-grid-watch: calendar_session_unavailable", file=sys.stderr)
        return "data_unavailable",None,[]
    end = min(limit,candidate)
    if end<=last:
        return "limit_reached" if candidate>limit else "no_new_session",None,[]
    try:
        result,evidence = extend(archive,inputs["primary"],end,STRATEGIES)
    except NoNewHedgeSession:
        return "limit_reached" if candidate>limit else "no_new_session",None,[]
    except HedgeHistoryRevision:
        return "revised_history",None,[]
    report = evidence.archive
    if len(json_bytes(report)) > hedge_archive_byte_limit(report):
        return "limit_reached",None,[]
    plan = inputs["hedge_plan"]
    path = next(path for path in result.paths if path.strategy=="hedge_"+plan["mode"])
    threshold = ledger_number(plan.get("minimum_inverse_correlation"))
    alerts = correlation_alerts(path.hedge_marks,last,threshold) if threshold is not None and 0<=threshold<=1 else []
    return "updated",report,alerts


def tick(execute=run_sql, check=evaluate):
    payload = execute(CLAIM)
    if not payload:
        return "idle"
    claim = json.loads(payload)
    watch, lease = (str(UUID(claim[key])) for key in ("watch","lease"))
    try:
        status,report,alerts = check(claim["archive"])
    except (ArithmeticError,KeyError,TypeError,ValueError,RuntimeError) as error:
        # Emit a fixed reason code without exception text or any study/account data.
        reason = "evaluation_failed"
        if isinstance(error, HedgeArchiveReplayError):
            reason = "archive_replay_failed"
        elif isinstance(error, HedgeGridHistoryUnavailable):
            reason = "market_history_unavailable"
        print(f"hedge-grid-watch: {reason}", file=sys.stderr)
        status,report,alerts = "data_unavailable",None,[]
    encoded = json_bytes(report).hex() if report is not None else None
    expression = "null::jsonb" if encoded is None else f"convert_from(decode('{encoded}','hex'),'UTF8')::jsonb"
    alert_data = json_bytes(alerts).hex()
    query = ("SELECT gvi_hedge_grid_watch_private.finish_alerts("
             f":'watch'::uuid,:'lease'::uuid,:'status',{expression},"
             f"convert_from(decode('{alert_data}','hex'),'UTF8')::jsonb);")
    result = execute(query,(("watch",watch),("lease",lease),("status",status)))
    return status if result=="t" else "stale"


def run_batch(run_tick=tick, clock=monotonic):
    deadline = clock() + CLAIM_WINDOW_SECONDS
    results = Counter()
    for _ in range(MAX_WATCHES_PER_RUN):
        if clock() >= deadline:
            break
        status = run_tick()
        if status == "idle":
            break
        results[status] += 1
    return results


def main():
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE")!="verify-full":
        return 1
    try:
        results = run_batch()
    except (OSError,KeyError,TypeError,ValueError,subprocess.SubprocessError):
        print("對沖網格風險巡檢未完成。")
        return 1
    summary = "、".join(f"{status} {count} 筆" for status, count in sorted(results.items()))
    print(f"對沖網格風險巡檢狀態 {summary or 'idle'}")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
