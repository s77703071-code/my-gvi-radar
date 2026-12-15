"""Authenticated Data API client for the server-owned simulated ledger."""

from decimal import Decimal
import json
import re
from uuid import UUID

import requests

from .accounts import _dual_grid_public_api_key, _supabase_auth_config
from .foundation import AccountScope, ServiceReadError


# Only these account RPCs use the existing private-data API schema.
# Other simulation / research RPCs keep their original profile.
_ACCOUNT_RESEARCH_RPC = frozenset({
    "gvi_read_account_watchlist",
    "gvi_save_account_watchlist",
    "gvi_read_account_research_note",
    "gvi_save_account_research_note",
})


class PaperTradeRejection(ValueError):
    pass


def request_simulation_rpc(account, procedure, payload):
    scope = AccountScope.from_session(account)
    token = account.get("access_token")
    if scope.cloud_id is None or not isinstance(token, str) or not token.strip():
        raise ServiceReadError(401)
    url, key = _supabase_auth_config()
    project = re.fullmatch(r"https://([a-z0-9]+)\.supabase\.co", url)
    if project is None or not _dual_grid_public_api_key(key, project.group(1)):
        raise ServiceReadError(403)
    headers = {"apikey": key, "Authorization": f"Bearer {token}"}
    if procedure in _ACCOUNT_RESEARCH_RPC:
        # All calls here are POST, including read RPCs.
        headers["Content-Profile"] = "gvi_portfolio_api"
    try:
        response = requests.post(
            f"{url}/rest/v1/rpc/{procedure}", json=payload, timeout=(5, 12), allow_redirects=False,
            headers=headers,
        )
    except requests.RequestException as error:
        raise ServiceReadError() from error
    if response.status_code not in (200, 400):
        raise ServiceReadError(response.status_code)
    try:
        result = json.loads(response.text, parse_float=Decimal)
    except (TypeError, ValueError) as error:
        raise ServiceReadError() from error
    if response.status_code == 400:
        if isinstance(result, dict) and result.get("code") == "22023":
            if procedure in ("gvi_research_save_strategy_archive","gvi_research_save_hedge_grid"):
                raise ValueError("研究證據未通過查核，或同一筆研究已有不同的存檔。")
            if procedure == "gvi_enqueue_backtest_job":
                raise ValueError("請核對本帳號的策略存檔，並確認進行中的背景回測少於三項。")
            if procedure in ("gvi_place_paper_trade", "gvi_place_competition_trade", "gvi_place_competition_short"):
                if result.get("message") == "未完成當日空單除息補償，請等候已核對的資料":
                    raise PaperTradeRejection("當日空單除息補償尚未入帳。請等候已核對的資料。")
                if result.get("message") == "先前交易日的借券費仍待查核":
                    raise PaperTradeRejection("先前交易日的借券費尚待查核，目前暫停新增曝險。")
                if result.get("message") == "賽事券源或風控服務暫停，暫不接受新增空單":
                    raise PaperTradeRejection("賽事券源或風控服務暫停，暫不接受新增空單。")
                raise PaperTradeRejection("模擬委託遭拒。請核對日期、持倉、可用現金和正式收盤價。")
            if procedure == "gvi_publish_competition":
                raise ValueError("賽事發布遭拒。請核對日期順序、人數、標的設定及賽規。")
            if procedure in ("gvi_publish_competition_with_short_policy","gvi_publish_competition_with_short_ai"):
                raise ValueError("空單賽事發布遭拒。請核對賽程、開賽門檻、交易標的及空單風控規則。")
            if procedure == "gvi_save_short_borrow_import":
                raise ValueError("券源封存未通過。請核對賽程、證據內容及台北 13:30 的收件時間。")
            if procedure == "gvi_pay_competition_short_fee":
                raise ValueError("補繳未受理。請核對賽期、可用的競賽現金及未繳借券費。")
            if procedure == "gvi_pay_competition_short_dividend":
                raise ValueError("補繳未受理。請核對賽期、可用的競賽現金及未繳現金股利補償。")
            if procedure == "gvi_pay_competition_short_cover_deficit":
                raise ValueError("補繳未受理。請核對賽期、可用的競賽現金及未繳回補缺口。")
            if procedure == "gvi_settle_competition_event":
                raise ValueError("目前不接受結算。請確認賽事已結束。")
            if procedure == "gvi_background_queue_competition_rewards":
                raise ValueError("目前無法排入背景發放。請核對結算、鎖定規則及啟用狀態。")
            if procedure.startswith("gvi_replay_"):
                raise ValueError("重播日誌格式或容量未通過查核，仍可保留本機下載。")
            if procedure == "gvi_redeem_member_store":
                raise ValueError("兌換未完成。請核對序號、效期、資格或點數。")
            if procedure in ("gvi_publish_member_store_item", "gvi_set_member_store_state"):
                raise ValueError("商城設定遭拒。請核對類型、期限及權益數量。")
            if procedure in ("gvi_start_lesson", "gvi_answer_lesson"):
                raise ValueError("課程操作未完成，請核對版本、開始狀態與答題選項。")
            if procedure == "gvi_set_lesson_reward":
                raise ValueError("獎勵設定未完成，請核對點數、效期、版本與是否已有規則。")
            if procedure.startswith("gvi_community_"):
                raise ValueError("社群操作未完成，請核對內容、期限與討論區狀態。")
            if procedure == "gvi_set_radar_watch":
                raise ValueError("請核對股票代碼、所選條件與 10 檔觀察上限。")
            if procedure == "gvi_set_hedge_grid_watch":
                raise ValueError("請核對研究快照，背景風險巡檢最多可追蹤五筆研究。")
            if procedure == "gvi_set_strategy_watch":
                raise ValueError("請核對股票代碼、均線週期、方向與 10 組提醒上限。")
            if procedure == "gvi_submit_research_ai_job":
                raise ValueError("請核對研究日期是否有共用正式收盤資料，以及背景解讀是否已達使用上限。")
            raise ValueError("目前不接受這項操作。請核對報名時間、隊伍名額或 AI 設定。")
        raise ServiceReadError()
    return result


def _request_dict(account, procedure, payload):
    result = request_simulation_rpc(account, procedure, payload)
    if not isinstance(result, dict):
        raise ServiceReadError()
    return result


def open_paper(account):
    result = _request_dict(account, "gvi_open_paper", {})
    if result.get("venue") != "paper" or result.get("currency") != "TWD":
        raise ServiceReadError()
    try:
        return str(UUID(result.get("account_id", "")))
    except (ValueError, TypeError, AttributeError) as error:
        raise ServiceReadError() from error


def read_paper(account, account_id):
    result = _request_dict(account, "gvi_read_simulation_ledger", {"p_account": account_id})
    if (result.get("account_id") != account_id or result.get("venue") != "paper"
            or result.get("currency") != "TWD" or not isinstance(result.get("positions"), list)
            or not isinstance(result.get("recent_fills"), list)):
        raise ServiceReadError()
    return result


def read_paper_quotes(account):
    result = _request_dict(account, "gvi_read_paper_quotes", {})
    if not isinstance(result.get("trading_day"), str) or not isinstance(result.get("quotes"), list):
        raise ServiceReadError()
    return result


def place_paper_trade(account, payload):
    return _validated_receipt(account, "gvi_place_paper_trade", payload)


def place_competition_trade(account, payload):
    return _validated_receipt(account, "gvi_place_competition_trade", payload)


def place_competition_short(account,payload):
    return _validated_receipt(account,"gvi_place_competition_short",payload)


def _validated_receipt(account, procedure, payload):
    receipt = _request_dict(account, procedure, payload)
    expected = {key: payload[parameter] for key, parameter in (
        ("operation_id", "p_operation"), ("symbol", "p_symbol"), ("side", "p_side"),
        ("shares", "p_shares"), ("trading_day", "p_expected_day"),
    )}
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ServiceReadError()
    return receipt
