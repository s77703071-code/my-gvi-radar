"""Publish versioned competition rules through the existing Super Admin authority."""

from datetime import datetime, time, timedelta
from decimal import Decimal
import math
import re
from uuid import UUID, uuid4

import pandas as pd
import streamlit as st

from .competition_roster_admin_view import render_bot_roster
from .competition_borrow_view import render_competition_borrow_import

from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .member_benefits_view import BENEFIT_LABELS
from .official_close import PILOT_SOURCES, TAIPEI
from .simulation_api import request_simulation_rpc
from .taiwan_closes import TAIWAN_TICKER


STATE_KEY = "workbench_competition_publication"
RATE_FIELDS = ("commission_rate", "sell_tax_rate", "slippage_rate")
LIMIT_FIELDS = ("max_order_shares", "max_position_shares")
SHORT_FIELDS = {
    "initial_margin_pct": ("初始保證金（%）", 0.000001, 100.0),
    "maintenance_margin_pct": ("維持保證金（%）", 0.000001, 100.0),
    "max_exposure_pct": ("空單曝險上限（%）", 0.000001, 500.0),
    "stop_loss_pct": ("空單停損（%）", 0.000001, 100.0),
    "max_annual_borrow_pct": ("年化借券費率上限（%）", 0.0, 99.999999),
}


def _trade_settings(frame, allowed_symbols=PILOT_SOURCES):
    if frame.empty:
        raise ValueError("請至少設定一檔可交易標的。")
    settings = []
    for row in frame.to_dict(orient="records"):
        symbol = row["symbol"]
        if symbol not in allowed_symbols:
            raise ValueError("請選擇已支援正式收盤價的交易標的。")
        rates = {}
        for name in RATE_FIELDS:
            value = row[name]
            if pd.isna(value) or not math.isfinite(value) or not 0 <= value < 100:
                raise ValueError("每檔交易標的都需填寫有效的費率百分比。")
            rates[name] = str(Decimal(str(value)) / 100)
        limits = {}
        for name in LIMIT_FIELDS:
            value = row[name]
            if pd.isna(value) or not math.isfinite(value) or value != int(value) or value < 1:
                raise ValueError("每檔交易標的都需填寫正整數股數上限。")
            limits[name] = int(value)
        if limits["max_order_shares"] > limits["max_position_shares"]:
            raise ValueError("部位股數上限不得小於單筆股數上限。")
        settings.append({"symbol": symbol, **rates, **limits})
    if len({item["symbol"] for item in settings}) != len(settings):
        raise ValueError("交易標的不可重複。")
    return settings


def benefit_entries(frame):
    benefits = []
    for row in frame.to_dict(orient="records"):
        kind, amount = row["kind"], row["amount"]
        if kind not in BENEFIT_LABELS:
            raise ValueError("請填寫有效的權益類型。")
        if pd.isna(amount) or not math.isfinite(amount) or amount <= 0:
            raise ValueError("請設定正數的獎勵數量。")
        benefit = {"kind": kind, "amount": amount}
        target = row["event_id"]
        if kind == "event_access":
            try:
                benefit["event_id"] = str(UUID(str(target).strip()))
            except ValueError as error:
                raise ValueError("活動資格需要已存在的活動識別。") from error
        elif not pd.isna(target) and str(target).strip():
            raise ValueError("僅活動資格可填寫活動識別。")
        expiry = row["expiry_days"]
        if not pd.isna(expiry):
            if kind != "points" or expiry < 1 or expiry != int(expiry):
                raise ValueError("有效天數只適用於點數，且須為正整數。")
            benefit["expiry_days"] = int(expiry)
        benefits.append(benefit)
    if not benefits:
        raise ValueError("請至少設定一列獎勵。")
    return benefits


def _short_policy(symbols, percentages, trade_rules):
    lot_symbols = {row["symbol"] for row in trade_rules
                   if row["max_order_shares"] >= 1000 and row["max_position_shares"] >= 1000}
    if (not symbols or len(set(symbols)) != len(symbols)
            or any(not re.fullmatch(r"[1-9][0-9]{3}\.TW", symbol) or symbol not in lot_symbols
                   for symbol in symbols)):
        raise ValueError("請選擇已設定交易規則的上市個股，空單標的的單筆與部位上限至少須為一張。")
    for field, value in percentages.items():
        label, minimum, maximum = SHORT_FIELDS[field]
        if value is None or not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError(f"請填寫有效的{label}。")
        if Decimal(str(value)).as_tuple().exponent < -6:
            raise ValueError(f"{label}最多填寫六位小數。")
    if percentages["maintenance_margin_pct"] > percentages["initial_margin_pct"]:
        raise ValueError("維持保證金不得高於初始保證金。")
    return {"version": "twse-close-borrow-v1", "symbols": symbols, **percentages}


def _reward_policy(frame):
    if frame.empty or any(pd.isna(rank) or rank < 1 or rank != int(rank) for rank in frame["rank"]):
        raise ValueError("請填寫有效的獎勵名次。")
    return [{"rank": int(rank), "benefits": benefit_entries(group)}
            for rank, group in frame.groupby("rank", sort=True)]


def _publish(account, state):
    try:
        payload = state["pending"]
        procedure = state.get("procedure") or ("gvi_publish_competition_with_short_policy" if "p_policy" in payload
                                                else "gvi_publish_competition")
        result = request_simulation_rpc(account, procedure, payload)
        if not isinstance(result, dict) or result.get("event_id") != payload["p_event"]:
            raise ServiceReadError()
    except ValueError as error:
        state["pending"] = None
        state["note"] = ("error", str(error))
    except (ServiceReadError, RuntimeError) as error:
        state["note"] = ("error", failure_message(error, "目前無法確認發布結果。重試會沿用相同賽事識別。"))
    else:
        state["pending"] = None
        state["note"] = ("success", "賽事已發布，賽程與規則已保存。")
    st.rerun()


def _local_datetime(label, day):
    date_col, time_col = st.columns(2)
    selected_day = date_col.date_input(f"{label}日期", day)
    selected_time = time_col.time_input(f"{label}時間", time(9, 0), step=300)
    return datetime.combine(selected_day, selected_time, TAIPEI).isoformat()


def render_competition_publisher(account):
    if not feature_enabled("GVI_COMPETITION_ADMIN"):
        return False
    try:
        allowed = request_simulation_rpc(account, "gvi_can_publish_competition", {})
    except (ServiceReadError, RuntimeError):
        return False
    if allowed is not True:
        return False
    areas = ("查看賽事","發布賽事","管理 AI 名單") if feature_enabled("GVI_COMPETITION_ROSTER_ADMIN") else ("查看賽事","發布賽事")
    if feature_enabled("GVI_COMPETITION_BORROW_IMPORT"):
        areas = (*areas,"核對空單券源")
    area = st.radio("賽事工作區",areas,horizontal=True,key="workbench_competition_admin_area")
    if area == "查看賽事":
        return False
    if area == "管理 AI 名單":
        render_bot_roster(account)
        return True
    if area == "核對空單券源":
        render_competition_borrow_import(account)
        return True
    st.subheader("發布模擬賽事")
    owner = AccountScope.from_session(account)
    state = st.session_state.get(STATE_KEY)
    if state is None or state["owner"] != owner:
        state = {"owner": owner, "pending": None}
        st.session_state[STATE_KEY] = state
    note = state.pop("note", None)
    if note:
        (st.success if note[0] == "success" else st.warning)(note[1])
    if state["pending"] is not None:
        if st.button("重試相同發布"):
            _publish(account, state)
        return True

    kind = st.radio("賽事類型", ("trading", "stock_pick"), horizontal=True,
                    format_func={"trading": "模擬交易賽", "stock_pick": "選股賽"}.get,
                    key="workbench_competition_publish_kind")
    today = datetime.now(TAIPEI).date()
    scoring_enabled = (feature_enabled("GVI_COMPETITION_SETTLEMENT")
                       and st.checkbox("在發布時鎖定自動計分規則"))
    rewards_available = feature_enabled("GVI_COMPETITION_REWARDS")
    rewards_enabled = scoring_enabled and rewards_available and st.checkbox("同時鎖定賽後獎勵")
    short_enabled = (kind == "trading" and feature_enabled("GVI_COMPETITION_SHORT_ADMIN")
                     and st.checkbox("在發布時鎖定模擬空單規則"))
    short_ai = (short_enabled and feature_enabled("GVI_COMPETITION_SHORT_AI")
                and st.checkbox("允許本場 AI 依賽前模式模擬借券賣出與買回"))
    trade_symbols = tuple(PILOT_SOURCES)
    if kind == "trading" and feature_enabled("GVI_COMPETITION_TAIWAN_CLOSE_SYNC"):
        try:
            supported = request_simulation_rpc(account, "gvi_competition_taiwan_symbols", {})
            if not isinstance(supported, list) or any(
                not isinstance(symbol, str) or not TAIWAN_TICKER.fullmatch(symbol) for symbol in supported
            ):
                raise ServiceReadError()
        except (ServiceReadError, RuntimeError) as error:
            st.warning(failure_message(error, "暫時無法核對其他標的，仍可使用既有的試行選項。"))
        else:
            trade_symbols = tuple(dict.fromkeys((*trade_symbols, *supported)))
    with st.form(f"workbench_competition_settings_{kind}"):
        title, revision = st.columns(2)
        name = title.text_input("賽事名稱", max_chars=120)
        version = revision.text_input("賽規版本", max_chars=80)
        registration_at = _local_datetime("開放報名", today)
        deadline = _local_datetime("報名截止", today + timedelta(days=1))
        starts_at = _local_datetime("賽事開始", today + timedelta(days=3))
        ends_at = _local_datetime("賽事結束", today + timedelta(days=8))
        if feature_enabled("GVI_COMMUNITY"):
            archive_enabled = st.checkbox("指定競賽討論區封存時間")
            discussion_archive_at = _local_datetime("討論封存",today + timedelta(days=15))
        else:
            archive_enabled, discussion_archive_at = False, None
        entrants, humans, teams = st.columns(3)
        min_entrants = entrants.number_input("最低參賽人數", min_value=1, value=None, step=1)
        min_humans = humans.number_input("最低真人數", min_value=0, value=None, step=1)
        min_teams = teams.number_input("最低有效隊伍數", min_value=1, value=None, step=1)
        size, bots = st.columns(2)
        team_size = size.number_input("每隊人數", min_value=1, value=None, step=1)
        ai_slots = bots.number_input("AI 參賽名額", min_value=0, value=None, step=1)
        modes = st.multiselect("可供真人選擇的 AI 授權", ("analysis", "approval", "autonomous"),
                               format_func={"analysis": "僅分析", "approval": "逐筆人工核准",
                                            "autonomous": "本賽事自主模擬"}.get)
        ai_model = st.text_input("賽事 AI 模型識別（選填）", max_chars=80)
        risk = st.text_area("公布的風控規則")
        scoring = st.text_area("公布的評分規則")
        rewards = st.text_area("公布的獎勵規則")
        access_required = rewards_available and st.checkbox("報名需要活動資格")
        if scoring_enabled:
            valuation_days = st.text_area("估值日（台北），以逗號或換行分隔",
                                          help="使用 YYYY-MM-DD，列出要採用的正式交易日。")
            first, second, third, fourth = st.columns(4)
            return_weight = first.number_input("報酬權重（%）", min_value=0, max_value=100, value=None)
            drawdown_weight = second.number_input("回撤權重（%）", min_value=0, max_value=100, value=None)
            volatility_weight = third.number_input("波動權重（%）", min_value=0, max_value=100, value=None)
            cost_weight = (fourth.number_input("成本權重（%）", min_value=0, max_value=100, value=None)
                           if kind == "trading" else 0)
            st.caption("本版以隊員分數平均排名。選股按第一個估值日等權建立名單。"
                       "分數由報酬加項，扣除回撤、波動與成本。波動採估值變動率的母體標準差。")
        if rewards_enabled:
            reward_columns = {
                "rank": st.column_config.NumberColumn("名次", min_value=1, step=1, required=True),
                "kind": st.column_config.SelectboxColumn("類型", options=tuple(BENEFIT_LABELS), required=True),
                "amount": st.column_config.NumberColumn("獎勵數量", min_value=0.01, required=True),
                "event_id": st.column_config.TextColumn("活動識別（活動資格適用）"),
                "expiry_days": st.column_config.NumberColumn("點數有效天數", min_value=1, step=1),
            }
            empty_rewards = pd.DataFrame({"rank": pd.Series(dtype="Int64"), "kind": pd.Series(dtype="str"),
                                          "amount": pd.Series(dtype="float64"), "event_id": pd.Series(dtype="str"),
                                          "expiry_days": pd.Series(dtype="Int64")})
            st.caption("權益類型 " + "、".join(f"{key}（{label}）" for key, label in BENEFIT_LABELS.items()))
            rule_rows = st.data_editor(empty_rewards, column_config=reward_columns, num_rows="dynamic", hide_index=True,
                                       key="workbench_competition_reward_rules")
        if kind == "trading":
            capital = st.number_input("每位參賽者虛擬起始本金（TWD）", min_value=1, value=None, step=1)
            columns = {
                "symbol": st.column_config.SelectboxColumn("標的", options=trade_symbols, required=True),
                "commission_rate": st.column_config.NumberColumn("手續費（%）", min_value=0.0, required=True),
                "sell_tax_rate": st.column_config.NumberColumn("賣出稅（%）", min_value=0.0, required=True),
                "slippage_rate": st.column_config.NumberColumn("滑價（%）", min_value=0.0, required=True),
                "max_order_shares": st.column_config.NumberColumn("單筆股數上限", min_value=1, step=1, required=True),
                "max_position_shares": st.column_config.NumberColumn("部位股數上限", min_value=1, step=1, required=True),
            }
            empty = pd.DataFrame({"symbol": pd.Series(dtype="str"),
                                  **{name: pd.Series(dtype="float64") for name in RATE_FIELDS},
                                  **{name: pd.Series(dtype="Int64") for name in LIMIT_FIELDS}})
            trade_rules = st.data_editor(empty, column_config=columns, num_rows="dynamic", hide_index=True,
                                         key="workbench_competition_trade_rules_editor")
            if short_enabled:
                short_symbols = st.multiselect("允許模擬借券賣出的標的",
                                               [code for code in trade_symbols
                                                if re.fullmatch(r"[1-9][0-9]{3}\.TW", code)])
                risk_columns = st.columns(len(SHORT_FIELDS))
                short_percentages = {
                    field: column.number_input(label, min_value=minimum, max_value=maximum, value=None,
                                               step=0.000001, format="%.6f")
                    for column, (field, (label, minimum, maximum)) in zip(risk_columns, SHORT_FIELDS.items())
                }
        else:
            pick_deadline = _local_datetime("選股截止", today + timedelta(days=2))
            pick_count = st.number_input("每份名單的標的數量", min_value=1, value=None, step=1)
            symbols = st.text_area("允許的標的代碼", help="以逗號或換行分隔。")
        submitted = st.form_submit_button("確認發布賽事")
    if not submitted:
        return True
    try:
        if not all(item.strip() for item in (name, version, risk, scoring, rewards)) or not modes:
            raise ValueError("請填寫名稱、版本、AI 授權選項及公開賽規。")
        numbers = (min_entrants, min_humans, min_teams, team_size, ai_slots)
        if any(number is None for number in numbers):
            raise ValueError("請填寫所有開賽門檻與名額。")
        config = {
            "name": name.strip(), "kind": kind, "rule_version": version.strip(),
            "registration_at": registration_at, "deadline": deadline, "starts_at": starts_at, "ends_at": ends_at,
            "min_entrants": min_entrants, "min_humans": min_humans, "min_teams": min_teams, "team_size": team_size,
            "ai_slots": ai_slots, "allowed_ai_modes": modes,
            "rule_snapshot": {"risk": risk.strip(), "scoring": scoring.strip(), "rewards": rewards.strip()},
        }
        if ai_model.strip():
            config["ai_model"] = ai_model.strip()
        elif short_ai:
            raise ValueError("設定 AI 模擬空單時，請填寫賽事模型識別。")
        if archive_enabled:
            config["discussion_archive_at"] = discussion_archive_at
        if access_required:
            config["requires_event_access"] = True
        if scoring_enabled:
            days = [value for value in re.split(r"[,，\s]+", valuation_days.strip()) if value]
            weights = (return_weight, drawdown_weight, volatility_weight, cost_weight)
            if len(days) < 2 or any(value is None for value in weights) or sum(weights) != 100 or return_weight == 100:
                raise ValueError("請輸入至少兩個估值日，並填寫合計 100% 且含其他面向的評分權重。")
            policy = {"valuation_days": days, "team_aggregation": "mean",
                      "weights": dict(zip(("return", "drawdown", "volatility", "cost"), weights))}
            if kind == "stock_pick":
                policy["pick_allocation"] = "equal_weight"
            config["scoring_policy"] = policy
        if rewards_enabled:
            config["reward_policy"] = _reward_policy(rule_rows)
        if kind == "trading":
            if capital is None:
                raise ValueError("請填寫賽事虛擬起始本金。")
            config.update(starting_capital=capital, trade_rules=_trade_settings(trade_rules, trade_symbols))
            if short_enabled:
                short_policy = _short_policy(short_symbols, short_percentages, config["trade_rules"])
        else:
            universe = [value for value in re.split(r"[,，\s]+", symbols.strip().upper()) if value]
            if pick_count is None or len(universe) < pick_count or len(set(universe)) != len(universe):
                raise ValueError("請提供足量且不重複的標的代碼。")
            config.update(pick_deadline=pick_deadline, pick_count=pick_count, pick_universe=universe)
    except ValueError as error:
        st.warning(str(error))
    else:
        state["pending"] = {"p_event": str(uuid4()), "p_config": config}
        state["procedure"] = "gvi_publish_competition_with_short_ai" if short_ai else None
        if short_enabled:
            state["pending"]["p_policy"] = short_policy
        _publish(account, state)
    return True
