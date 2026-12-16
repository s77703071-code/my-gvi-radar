"""Account-scoped persistence of research evidence explicitly saved by a user."""

from decimal import Decimal
import json
import re
from uuid import UUID

import requests

from .accounts import _dual_grid_public_api_key, _supabase_auth_config
from .foundation import AccountScope, ServiceReadError
from .hedge_grid_history_codec import hedge_archive_byte_limit
from .research_strategy_evidence import json_bytes
from .research_workflow import RESEARCH_VERSION
from .simulation_api import request_simulation_rpc


def _quote_snapshot(quote):
    if quote is None:
        return None
    return {
        "as_of": quote.as_of.isoformat() if quote.as_of else None,
        "kind": quote.kind.value,
        "status": quote.status.value,
        "source": quote.source,
        "currency": quote.currency,
        "price": str(quote.price) if quote.price is not None else None,
        "retrieved_at": quote.retrieved_at.isoformat() if quote.retrieved_at else None,
        "market": quote.market,
        "published_at": quote.published_at.isoformat() if quote.published_at else None,
    }


def research_snapshot(run, decision, ai_analysis):
    decision = decision.strip()
    if run.demo:
        raise ValueError("固定示範不會寫入研究日誌。")
    if not decision or len(decision) > 1000:
        raise ValueError("請填寫 1 至 1,000 字的研究決策。")
    return {
        "started_at": run.started_at.isoformat(),
        "previous_run_id": run.previous_run_id,
        "symbol": run.symbol,
        "rule_version": RESEARCH_VERSION,
        "proposed_twd": str(run.proposed) if run.proposed is not None else None,
        "strategy_market": run.strategy_market,
        "scenario": None if run.scenario is None else [str(rate) for rate in run.scenario],
        "decision": decision,
        "steps": [{name: getattr(step, name) for name in ("name", "status", "source", "evidence", "checked_at")}
                  for step in run.steps],
        "ai_analysis": ai_analysis,
        "quote": _quote_snapshot(run.quote),
        "official_close": _quote_snapshot(run.official_close),
    }


def _journal_request(account, method, *, params=None, payload=None):
    return research_table_request(account, "gvi_research_journal", method, params=params, payload=payload)


def research_table_request(account, table, method, *, params=None, payload=None, representation=False):
    methods = {"gvi_research_journal": {"GET", "POST"},
               "gvi_research_drafts": {"GET", "POST", "PATCH", "DELETE"},
               "gvi_grid_trade_records": {"GET", "POST"}}
    if method not in methods.get(table, ()):
        raise ValueError("Unknown research table or action")
    try:
        scope = AccountScope.from_session(account)
    except ValueError as error:
        raise ServiceReadError(401) from error
    token = account.get("access_token")
    if scope.cloud_id is None or not isinstance(token, str) or not token.strip():
        raise ServiceReadError(401)
    url, key = _supabase_auth_config()
    project = re.fullmatch(r"https://([a-z0-9]+)\.supabase\.co", url)
    if project is None or not _dual_grid_public_api_key(key, project.group(1)):
        raise ServiceReadError(403)
    headers = {"apikey": key, "Authorization": f"Bearer {token}"}
    if representation:
        headers["Prefer"] = "return=representation"
    try:
        return requests.request(
            method, f"{url}/rest/v1/{table}", params=params, json=payload,
            headers=headers,
            timeout=(5, 12), allow_redirects=False,
        )
    except requests.RequestException as error:
        raise ServiceReadError() from error


def read_research_journal(account, run_id=None, *, day_range=None, offset=0):
    owner = AccountScope.from_session(account).cloud_id
    params = {
        "select": "user_id,run_id,saved_at,snapshot",
        "user_id": f"eq.{owner}",
        "order": "saved_at.desc,run_id.desc",
        "limit": "30",
    }
    if run_id is not None:
        params["run_id"] = f"eq.{UUID(run_id)}"
    if day_range is not None:
        start, end = day_range
        params["and"] = f"(saved_at.gte.{start.isoformat()},saved_at.lt.{end.isoformat()})"
    if offset:
        params["offset"] = str(offset)
    response = _journal_request(account, "GET", params=params)
    if response.status_code != 200:
        raise ServiceReadError(response.status_code)
    rows = json.loads(response.text, parse_float=Decimal) if day_range is not None else response.json()
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or row.get("user_id") != str(owner)
        or not isinstance(row.get("snapshot"), dict)
        or (run_id is not None and row.get("run_id") != str(UUID(run_id))) for row in rows
    ):
        raise ServiceReadError()
    return rows


def read_strategy_archive(account, run_id):
    identifier = str(UUID(run_id))
    row = request_simulation_rpc(account, "gvi_research_read_strategy_archive", {"p_run": identifier})
    if row is None:
        return None
    if not isinstance(row, dict) or row.get("run_id") != identifier or not isinstance(row.get("record"), dict):
        raise ServiceReadError()
    return row


def save_research_journal(account, run, decision, ai_analysis=None, *, archive=None):
    snapshot = research_snapshot(run, decision, ai_analysis)
    if len(json.dumps(snapshot, ensure_ascii=False).encode("utf-8")) > 20000:
        raise ValueError("研究資料超出保存上限。請取消附加 AI 解讀後再試。")
    if archive is not None:
        if len(json_bytes(archive)) > hedge_archive_byte_limit(archive):
            raise ValueError("日線驗證證據超出保存上限。仍可只保存研究決策。")
        identifier = str(UUID(run.run_id))
        snapshot["strategy_archive"] = archive["input_digest"]
        procedure = ("gvi_research_save_hedge_grid" if archive.get("kind") == "hedge_grid"
                     else "gvi_research_save_strategy_archive")
        response = request_simulation_rpc(account, procedure,
                                          {"p_run": identifier, "p_snapshot": snapshot, "p_evidence": archive})
        if response != identifier:
            raise ServiceReadError()
        return
    response = _journal_request(
        account, "POST", payload={"run_id": str(UUID(run.run_id)), "snapshot": snapshot},
    )
    if response.status_code == 201:
        return
    if response.status_code == 409:
        body = response.json()
        if isinstance(body, dict) and body.get("code") == "23505":
            rows = read_research_journal(account, run.run_id)
            if rows and rows[0]["snapshot"] == snapshot:
                return
            raise ValueError("這次研究已有保存的日誌。請重新執行研究以另存新決策。")
    raise ServiceReadError(response.status_code)
