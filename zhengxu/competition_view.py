"""Signed-in registration and schedule for virtual competitions."""

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP, localcontext
from uuid import UUID, uuid4

import streamlit as st

from .discipline_view import render_discipline
from .asset_state import ledger_number

from .community_view import render_community
from .competition_admin_view import render_competition_publisher
from .competition_ai_view import render_contest_ai, render_contest_pick_ai
from .competition_settlement_view import render_contest_settlement
from .competition_short_view import render_competition_shorts
from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .official_close import TAIPEI
from .paper_view import _render_balance, _submit_trade
from .simulation_api import place_competition_trade, request_simulation_rpc


STATE_LABELS = {"registration": "報名階段", "locked": "名單鎖定", "running": "進行中",
                "cancelled": "已取消", "ended": "已結束"}
MODE_LABELS = {"analysis": "僅分析", "approval": "我逐筆核准", "autonomous": "本賽事自主模擬"}
KIND_LABELS = {"trading": "模擬交易賽", "stock_pick": "選股賽"}


def _display_time(value):
    return datetime.fromisoformat(value).astimezone(TAIPEI).strftime("%Y-%m-%d %H:%M")


def _change_entry(account, action, fields):
    try:
        response = request_simulation_rpc(account, action, fields)
        if action in ("gvi_join_competition", "gvi_submit_competition_picks") and (
            not isinstance(response, dict) or response.get("event_id") != fields["p_event"]
        ):
            raise ServiceReadError()
        if action == "gvi_withdraw_competition" and type(response) is not bool:
            raise ServiceReadError()
    except ValueError as error:
        st.warning(str(error))
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法確認是否完成，請重新整理查看報名狀態。"))
    else:
        st.rerun()


def _registration(account, event):
    my_entry = event.get("my_entry")
    if my_entry is not None:
        st.text(f"我的隊伍 · {my_entry['team_name']} · AI {MODE_LABELS[my_entry['ai_mode']]}")
        if event["state"] in ("locked", "running", "ended"):
            st.caption("已符合名單資格。" if my_entry["qualified"] else "隊伍未符合開賽資格。")
        if my_entry["invite"]:
            st.caption("隊伍邀請碼")
            st.code(my_entry["invite"], language=None)
        if event["can_join"] and st.button("撤回我的報名", key=f"workbench_contest_withdraw_{event['id']}"):
            _change_entry(account, "gvi_withdraw_competition", {"p_event": event["id"]})
        return
    if not event["can_join"]:
        return
    with st.form(f"workbench_contest_join_{event['id']}"):
        if risk := (event.get("rule_snapshot") or {}).get("risk"):
            st.text(risk)
        name, invite = st.columns(2)
        team = name.text_input("新隊伍名稱", max_chars=60)
        code = invite.text_input("加入隊伍的邀請碼", max_chars=36) if event["team_size"] > 1 else ""
        selected_mode = st.selectbox("本場賽事的 AI 授權", tuple(event["allowed_ai_modes"]), index=None,
                                     format_func=MODE_LABELS.get)
        submitted = st.form_submit_button("確認報名")
    if not submitted:
        return
    if (bool(team.strip()) == bool(code.strip())) or selected_mode is None:
        st.warning("請提供新隊伍名稱或邀請碼，並選擇 AI 授權。")
        return
    try:
        invitation = str(UUID(code.strip())) if code.strip() else None
    except ValueError:
        st.warning("邀請碼格式不符。")
        return
    _change_entry(account, "gvi_join_competition", {
        "p_event": event["id"], "p_invite": invitation,
        "p_team_name": team.strip() or None, "p_ai_mode": selected_mode,
    })


def _stock_picks(account, event):
    if event["kind"] != "stock_pick" or event.get("pick_deadline") is None:
        return
    st.caption(f"選股截止（台北）{_display_time(event['pick_deadline'])}。每份名單 {event['pick_count']} 檔。")
    if event["my_picks"]:
        st.text("已鎖定的選股名單 · " + "、".join(event["my_picks"]))
    elif event["can_pick"]:
        with st.form(f"workbench_contest_picks_{event['id']}"):
            picks = st.multiselect("選股名單", event["pick_universe"], max_selections=event["pick_count"])
            st.caption("名單送出後鎖定。")
            submitted = st.form_submit_button("送出選股名單")
        if submitted:
            if len(picks) != event["pick_count"]:
                st.warning(f"請選擇 {event['pick_count']} 檔標的。")
            else:
                _change_entry(account, "gvi_submit_competition_picks", {
                    "p_event": event["id"], "p_symbols": picks,
                })


def _competition_order_preview(ledger, quote, side, shares):
    """Apply the locked contest's long-only costs to a read-only account snapshot."""
    cash = ledger_number(ledger.get("cash"))
    price, fee_rate, tax_rate, slippage = (
        ledger_number(quote.get(key)) for key in ("price","commission_rate","sell_tax_rate","slippage_rate")
    )
    order_cap, position_cap = quote.get("max_order_shares"), quote.get("max_position_shares")
    holdings = [row.get("shares") for row in ledger["positions"] if row.get("symbol")==quote["symbol"]]
    if (cash is None or cash<0 or price is None or price<=0 or side not in ("buy","sell")
            or any(rate is None or not 0<=rate<1 for rate in (fee_rate,tax_rate,slippage))
            or fee_rate+tax_rate>=1 or type(order_cap) is not int or type(position_cap) is not int
            or not 0<order_cap<=position_cap or len(holdings)>1
            or any(type(held) is not int or held<0 for held in holdings)):
        raise ValueError("目前無法核對正式收盤價、賽規成本或本場持倉。")
    held = holdings[0] if holdings else 0
    if not 0<shares<=order_cap:
        raise ValueError("超過本標的單筆股數限制。")
    direction = 1 if side=="buy" else -1
    after = held + direction * shares
    if after<0:
        raise ValueError("本場賣出股數超過持有數量。")
    if side=="buy" and after>position_cap:
        raise ValueError("買進後會超過本場賽規的部位上限。")
    quantum = Decimal("0.000000000001")
    with localcontext() as arithmetic:
        arithmetic.prec = 70
        execution = (price * (1 + direction * slippage)).quantize(quantum,rounding=ROUND_HALF_UP)
        gross = execution * shares
        commission = (gross * fee_rate).quantize(quantum,rounding=ROUND_HALF_UP)
        tax = (gross * tax_rate).quantize(quantum,rounding=ROUND_HALF_UP) if side=="sell" else Decimal(0)
        balance = cash - direction * gross - commission - tax
    if balance<0:
        raise ValueError("本場可用現金不足以支付委託及成本。")
    return {"試算成交價（TWD）":execution,"手續費（TWD）":commission,"交易稅（TWD）":tax,
            "預計現金餘額（TWD）":balance,"預計持有股數":after}


def _trading_contest(account, event):
    if (event["kind"] != "trading" or event["state"] not in ("running", "ended")
            or not (event["my_entry"] or {}).get("qualified")):
        return
    owner = AccountScope.from_session(account)
    sessions = st.session_state.get("workbench_competition_orders")
    if sessions is None or sessions["owner"] != owner:
        sessions = {"owner": owner, "events": {}}
        st.session_state["workbench_competition_orders"] = sessions
    state = sessions["events"].setdefault(event["id"], {"pending": None})
    st.subheader("本場競賽帳本")
    notice = state.pop("notice", None)
    if notice:
        (st.success if notice[0] == "success" else st.warning)(notice[1])
    if state["pending"]:
        pending = state["pending"]
        st.info(f"待確認委託 · {pending['p_symbol']} · {pending['p_shares']:,} 股")
        if st.button("重試相同競賽委託"):
            _submit_trade(account, state, place_competition_trade)
    try:
        snapshot = request_simulation_rpc(account, "gvi_competition_portfolio", {"p_event": event["id"]})
        ledger, quotes, day = snapshot["ledger"], snapshot["quotes"], snapshot["trading_day"]
        if ledger.get("venue") != "competition" or ledger.get("competition_id") != event["id"]:
            raise ServiceReadError()
    except (ServiceReadError, KeyError, TypeError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法讀取本場競賽帳本。"))
        return
    _render_balance(ledger, quotes, day)
    orders, positions, fills = st.tabs(("競賽委託", "競賽持倉", "已成交委託"))
    with orders:
        if event["state"] == "ended":
            st.info("賽事已結束，可查閱已成交紀錄。")
        elif not quotes:
            st.info("目前沒有符合賽規與資料時間窗的正式收盤價。")
        elif not state["pending"]:
            st.dataframe(quotes, hide_index=True, width="stretch", column_config={
                "symbol": "代碼", "price": "正式收盤價", "source": "來源", "observed_at": "取得時間",
                "max_order_shares": "單筆股數上限", "max_position_shares": "部位股數上限",
                "commission_rate": "手續費率", "sell_tax_rate": "交易稅率", "slippage_rate": "滑價率",
            })
            by_symbol = {quote["symbol"]: quote for quote in quotes}
            order_key = f"workbench_competition_trade_{event['id']}"
            selection, direction, quantity = st.columns(3)
            symbol = selection.selectbox("競賽標的",tuple(by_symbol),key=order_key+"_symbol")
            side = direction.selectbox("方向",("buy","sell"),format_func={"buy":"買進","sell":"賣出"}.get,
                                       key=order_key+"_side")
            shares = quantity.number_input("委託股數",min_value=1,value=1,step=1,
                                           max_value=max(q["max_order_shares"] for q in quotes),
                                           key=order_key+"_quantity")
            try:
                estimate = _competition_order_preview(ledger,by_symbol[symbol],side,shares)
            except ValueError as error:
                st.info(str(error))
                estimate = None
            else:
                st.caption("依該場賽規與目前帳本估算，成交時由後端重新核對。")
                st.dataframe([{label: f"{value:,.12f}".rstrip("0").rstrip(".") if isinstance(value,Decimal) else value
                               for label,value in estimate.items()}],hide_index=True,width="stretch")
            placed = st.button("送出競賽委託",key=order_key,disabled=estimate is None)
            if placed and estimate is not None:
                state["pending"] = {"p_event": event["id"], "p_operation": str(uuid4()),
                                    "p_symbol": symbol, "p_side": side, "p_shares": shares, "p_expected_day": day}
                _submit_trade(account, state, place_competition_trade)
    with positions:
        if ledger["positions"]:
            st.dataframe(ledger["positions"], hide_index=True, width="stretch",
                         column_config={"symbol": "代碼", "shares": "股數"})
        else:
            st.info("本場沒有持倉。")
    with fills:
        if ledger["recent_fills"]:
            columns = ("trading_day", "symbol", "side", "shares", "execution_price", "commission", "tax", "source")
            rows = [{key: str(fill.get(key, "")) for key in columns} for fill in ledger["recent_fills"]]
            st.dataframe(rows, hide_index=True, width="stretch", column_config={
                "trading_day": "成交日", "symbol": "代碼", "side": "方向", "shares": "股數",
                "execution_price": "成交價", "commission": "手續費", "tax": "交易稅", "source": "行情來源",
            })
        else:
            st.info("本場尚無成交。")


def render_competition(account):
    st.title("模擬競賽")
    render_discipline("competition")
    if render_competition_publisher(account):
        return
    try:
        events = request_simulation_rpc(account, "gvi_competition_events", {})
        if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
            raise ServiceReadError()
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法讀取賽事。"))
        return
    if not events:
        st.info("目前沒有可查看的賽事。")
        return
    by_id = {event["id"]: event for event in events}
    event_id = st.selectbox(
        "賽事", tuple(by_id),
        format_func=lambda key: f"{by_id[key]['name']} · {KIND_LABELS[by_id[key]['kind']]}",
        key="workbench_competition_selector",
    )
    event = by_id[event_id]
    window, schedule, eligibility = st.columns(3)
    window.metric("狀態", STATE_LABELS[event["state"]])
    schedule.caption(f"報名截止（台北）{_display_time(event['deadline'])}")
    schedule.caption(f"賽期（台北）{_display_time(event['starts_at'])} 至 {_display_time(event['ends_at'])}")
    eligibility.caption(f"每隊 {event['team_size']} 人，至少 {event['min_teams']} 支有效隊伍。")
    eligibility.caption(f"至少 {event['min_entrants']} 位參賽者，真人至少 {event['min_humans']} 位。")
    st.caption(f"賽規版本 {event['rule_version']}")
    if event.get("discussion_archive_at"):
        st.caption(f"本場討論於 {_display_time(event['discussion_archive_at'])}（台北）封存。")
    if event.get("requires_event_access"):
        st.caption("此賽事須具備對應的活動資格。")
    if event["cancellation_counts"] is not None:
        actual = event["cancellation_counts"]
        st.warning(f"報名截止時僅有 {actual['teams']} 隊符合隊伍規則，合計 {actual['entrants']} 位"
                   f"參賽者（真人 {actual['humans']} 位），未達本場開賽門檻。")
    if event["my_notices"]:
        st.text("我的賽務通知 · " + "、".join(STATE_LABELS[notice] for notice in event["my_notices"]))
    with st.expander("賽規"):
        st.json(event["rule_snapshot"], expanded=False)
    _registration(account, event)
    _stock_picks(account, event)
    _trading_contest(account, event)
    render_competition_shorts(account,event)
    render_contest_ai(account, event)
    render_contest_pick_ai(account,event)
    render_contest_settlement(account, event)
    if feature_enabled("GVI_COMMUNITY") and st.toggle("顯示本場公告與討論",key=f"workbench_event_forum_{event['id']}"):
        render_community(account,event["id"],can_post=bool(event["my_entry"]) and event["state"]!="cancelled")
