"""Present the signed-in participant's separate competition short book."""

from datetime import date
from uuid import UUID, uuid4

import streamlit as st

from .asset_state import ledger_number
from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .paper_view import _submit_trade
from .simulation_api import place_competition_short, request_simulation_rpc


STATE = "workbench_competition_short_orders"
SIDE = {"short":"借券賣出","cover":"買回空單"}
REASON = {"maintenance":"低於維持保證金","stop_loss":"達到停損價"}
CHARGES = {
    "fee":("借券費","gvi_own_competition_short_fees","gvi_pay_competition_short_fee","以競賽虛擬現金補繳"),
    "dividend":("現金股利補償","gvi_own_competition_short_dividends","gvi_pay_competition_short_dividend","補繳現金股利補償"),
    "cover":("強制回補缺口","gvi_own_competition_short_cover_deficits","gvi_pay_competition_short_cover_deficit","補繳強制回補缺口"),
}


def _pay_short_charge(account, state, procedure, title):
    pending = state["pending"]
    try:
        receipt = request_simulation_rpc(account, procedure, pending)
        paid = ledger_number(receipt.get("paid")) if isinstance(receipt, dict) else None
        match_fields = {"p_day":"trading_day","p_symbol":"symbol","p_cover":"cover_id"}
        if (paid is None or paid <= 0 or receipt.get("operation_id") != pending["p_operation"]
                or receipt.get("event_id") != pending["p_event"]
                or any(receipt.get(field) != pending[param] for param,field in match_fields.items() if param in pending)):
            raise ServiceReadError()
    except ValueError:
        state.update(pending=None, notice=("warning",f"補繳未受理。請核對賽期、競賽現金及未繳{title}。"))
    except (ServiceReadError, RuntimeError) as error:
        state["notice"] = ("warning",failure_message(error,"目前無法核對補繳結果，重試會沿用原操作識別。"))
    else:
        state.update(pending=None, notice=("success",f"已補繳競賽{title} NT$ {paid.normalize():,f}。"))
    st.rerun()


def _charge_label(item):
    day,symbol,cover = item
    return " · ".join(part for part in (day.isoformat(),symbol,cover[-8:] if cover else None) if part)


def _render_short_charges(account, event_id, state, key, *, kind="fee"):
    title,balance_rpc,payment_rpc,label = CHARGES[kind]
    st.markdown(f"**已列帳{title}**")
    if notice := state.pop("notice",None):
        (st.success if notice[0] == "success" else st.warning)(notice[1])
    if pending := state["pending"]:
        st.caption(f"待確認補繳 · {state['selected_label']}")
        if st.button(f"重試相同{title}補繳", key=key+"_retry"):
            _pay_short_charge(account,state,payment_rpc,title)
        return
    try:
        balance = request_simulation_rpc(account,balance_rpc,{"p_event":event_id})
        if (not isinstance(balance,dict) or balance.get("event_id") != event_id
                or type(balance.get("open")) is not bool or not isinstance(balance.get("charges"),list)):
            raise ServiceReadError()
        cash = ledger_number(balance.get("cash"))
        charges = {(date.fromisoformat(row["trading_day"]),row.get("symbol"),row.get("cover_id")):ledger_number(row["balance"])
                   for row in balance["charges"]}
        if (cash is None or cash < 0 or len(charges) != len(balance["charges"])
                or any(amount is None or amount <= 0 for amount in charges.values())
                or any((symbol is not None if kind=="fee" else not isinstance(symbol,str) or not symbol)
                       for _,symbol,_ in charges)
                or any((not isinstance(cover,str) or str(UUID(cover))!=cover) if kind=="cover" else cover is not None
                       for _,_,cover in charges)):
            raise ServiceReadError()
    except (KeyError, TypeError, ValueError, ServiceReadError, RuntimeError) as error:
        st.caption(failure_message(error,f"目前無法核對本場{title}。"))
        return
    if not charges:
        st.caption(f"目前無已列帳的應付{title}。")
        return
    if not balance["open"] or cash <= 0:
        st.caption("目前無法補繳。請核對賽期與本場可用虛擬現金。")
        st.dataframe([{"紀錄":_charge_label(item),"未繳（TWD）":str(amount)}
                      for item,amount in charges.items()],hide_index=True)
        return
    selected = st.selectbox(f"{title}紀錄", tuple(charges), key=key+"_day",
                            format_func=_charge_label)
    st.caption(f"未繳 NT$ {charges[selected].normalize():,f} · 本場虛擬現金 NT$ {cash.normalize():,f}。"
               "補繳以所選紀錄尚未繳清的金額為限，可用現金不足時保留餘額。")
    if st.button(label, key=key+"_submit"):
        day,symbol,cover = selected
        pending = {"p_event":event_id,"p_operation":str(uuid4())}
        if cover:
            pending["p_cover"] = cover
        else:
            pending["p_day"] = day.isoformat()
            if symbol:
                pending["p_symbol"] = symbol
        state.update(pending=pending,selected_label=_charge_label(selected))
        _pay_short_charge(account,state,payment_rpc,title)


def render_competition_shorts(account,event):
    if (not feature_enabled("GVI_COMPETITION_SHORT") or event["kind"]!="trading"
            or event["state"] not in ("running","ended") or not (event.get("my_entry") or {}).get("qualified")):
        return
    event_id = event["id"]
    try:
        portfolio = request_simulation_rpc(account,"gvi_competition_short_portfolio",{"p_event":event_id})
        if not isinstance(portfolio,dict) or portfolio.get("event_id")!=event_id:
            raise ServiceReadError()
        if portfolio.get("status")=="not_applicable":
            return
        if portfolio.get("status")!="ready" or any(not isinstance(portfolio.get(field),list)
                                                   for field in ("positions","quotes","fills","pending_covers")):
            raise ServiceReadError()
    except (ServiceReadError,RuntimeError) as error:
        st.info(failure_message(error,"目前無法核對本場空單帳本。"))
        return

    scope = AccountScope.from_session(account)
    session = st.session_state.get(STATE)
    if session is None or session["scope"]!=scope:
        session = {"scope":scope,"orders":{}}
        st.session_state[STATE] = session
    state = session["orders"].setdefault(event_id,{"pending":None})
    key = f"workbench_competition_short_{event_id}"
    with st.expander("本場空單與借券委託"):
        st.caption("依本場鎖定規則及證交所正式收盤試算。空單與多頭使用本場競賽帳本。")
        marks = portfolio.get("marks")
        if isinstance(marks,dict) and marks.get("status")=="complete":
            for column,label,item in zip(st.columns(3),("本場淨值","空單負債","維持保證金"),
                                         ("equity","short_liability","maintenance_required"),strict=True):
                value = ledger_number(marks.get(item))
                column.metric(label,f"NT$ {value:,.2f}" if value is not None else "待核對")
        else:
            st.caption("目前缺少可核對的本場空單估值。")
        holdings = {row["symbol"]:row["shares"] for row in portfolio["positions"]}
        if holdings:
            st.dataframe(portfolio["positions"],hide_index=True,width="stretch",column_config={
                "symbol":"代碼","shares":"空單股數","average_entry_price":"平均建立價格",
            })
        for case in portfolio["pending_covers"]:
            st.warning(f"{case['symbol']} · {case['triggered_on']} · {REASON.get(case['reason'],'待回補')}")
        if portfolio["fills"]:
            st.dataframe([{
                "日期": row["trading_day"],"代碼":row["symbol"],"方向":SIDE[row["side"]],
                "股數":row["shares"],"試算成交價":row["execution_price"],
                "手續費":row["commission"],"交易稅":row["tax"],
            } for row in portfolio["fills"]],hide_index=True,width="stretch")
        if feature_enabled("GVI_COMPETITION_SHORT_FEE_PORTAL"):
            _render_short_charges(account,event_id,state.setdefault("fees",{"pending":None}),key+"_fees")
        if feature_enabled("GVI_COMPETITION_SHORT_DIVIDEND_PORTAL"):
            _render_short_charges(account,event_id,state.setdefault("dividends",{"pending":None}),key+"_dividends",
                                  kind="dividend")
        if feature_enabled("GVI_COMPETITION_SHORT_COVER_PAYMENT"):
            _render_short_charges(account,event_id,state.setdefault("cover_deficits",{"pending":None}),
                                  key+"_cover_deficits",kind="cover")
        notice = state.pop("notice",None)
        if notice:
            (st.success if notice[0]=="success" else st.warning)(notice[1])
        if state["pending"] is not None:
            pending = state["pending"]
            st.info(f"待確認委託 · {pending['p_symbol']} · {pending['p_shares']:,} 股")
            if st.button("重試相同空單委託",key=key+"_retry"):
                _submit_trade(account,state,place_competition_short)
            return
        if portfolio.get("state")!="running":
            return
        quotes = {quote["symbol"]:quote for quote in portfolio["quotes"] if quote["max_order_shares"]>=1000}
        if not quotes:
            st.info("目前沒有可核對的本場正式收盤價。")
            return
        symbol = st.selectbox("空單標的",tuple(quotes),key=key+"_symbol")
        choices = ("short","cover") if holdings.get(symbol,0)>=1000 else ("short",)
        side = st.radio("空單方向",choices,horizontal=True,format_func=SIDE.get,key=key+"_side")
        quote = quotes[symbol]
        maximum = quote["max_order_shares"]
        if side=="cover":
            maximum = min(maximum,holdings[symbol])
        lots = st.number_input("整張數量",min_value=1,max_value=maximum//1000,value=1,step=1,key=key+"_lots")
        st.caption(f"正式收盤價 {quote['price']} TWD · {quote['observed_at']}")
        if st.button("送出空單委託",key=key+"_submit"):
            state["pending"] = {
                "p_event":event_id,"p_operation":str(uuid4()),"p_symbol":symbol,"p_side":side,
                "p_shares":lots*1000,"p_expected_day":portfolio["trading_day"],"p_observed_at":quote["observed_at"],
            }
            _submit_trade(account,state,place_competition_short)
