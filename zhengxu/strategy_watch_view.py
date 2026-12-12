"""Manage daily moving-average subscriptions and read recorded evidence."""

from datetime import date
from decimal import Decimal
from uuid import UUID

import streamlit as st

from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .radar_daily import radar_reference
from .simulation_api import request_simulation_rpc


DIRECTIONS = {"golden":"向上交叉","death":"向下交叉"}
RULE_FIELDS = ("symbol","fast","slow","direction")


def _description(rule):
    symbol,fast,slow,direction = rule
    return f"{symbol} · MA{fast}／MA{slow} {DIRECTIONS[direction]}"


def _set_subscription(account, rule, subscribed):
    symbol,fast,slow,direction = rule
    name,*_ = radar_reference(symbol)
    if type(fast) is not int or type(slow) is not int or not 1<=fast<slow<=240 or direction not in DIRECTIONS:
        raise ValueError("請選擇交叉方向，並輸入 1 到 240 根、快線短於慢線的週期。")
    update = request_simulation_rpc(account,"gvi_set_strategy_watch",{
        "p_symbol":name,"p_fast":fast,"p_slow":slow,"p_direction":direction,"p_subscribed":subscribed,
    })
    if update is not subscribed:
        raise ServiceReadError()


def render_strategy_watches(account, symbol):
    if not account or not feature_enabled("GVI_STRATEGY_WATCH"):
        return
    scope = AccountScope.from_session(account)
    if scope.cloud_id is None:
        return
    if st.session_state.get("strategy_watch_owner") != scope:
        for key in tuple(st.session_state):
            if key.startswith("strategy_watch_"):
                del st.session_state[key]
        st.session_state["strategy_watch_owner"] = scope

    with st.expander("日線均線提醒"):
        try:
            data = request_simulation_rpc(account,"gvi_strategy_watches",{})
            if not isinstance(data,list):
                raise ServiceReadError()
            rules = [tuple(entry[field] for field in RULE_FIELDS) for entry in data]
            captions = {_description(rule):rule for rule in rules}
        except (KeyError,TypeError,ValueError,ServiceReadError) as error:
            st.warning(failure_message(error,"目前無法讀取均線提醒。"))
            return
        st.caption("每帳號最多 10 組。背景工作在有效日線收盤後查核你指定的交叉方向。")
        selected = st.selectbox("提醒清單",("",*captions),format_func=lambda value:value or "新增提醒",
                                key="strategy_watch_selected")
        try:
            if selected:
                if st.button("停止提醒",key="strategy_watch_remove"):
                    _set_subscription(account,captions[selected],False)
                    st.rerun()
                return
            with st.form("strategy_watch_form"):
                ticker = st.text_input("股票代碼",value=symbol,key=f"strategy_watch_symbol_{symbol}")
                fast_column,slow_column = st.columns(2)
                fast = fast_column.number_input("快線根數",min_value=1,max_value=239,value=None,step=1,
                                                key="strategy_watch_fast")
                slow = slow_column.number_input("慢線根數",min_value=2,max_value=240,value=None,step=1,
                                                key="strategy_watch_slow")
                direction = st.selectbox("交叉方向",tuple(DIRECTIONS),index=None,format_func=DIRECTIONS.__getitem__,
                                         key="strategy_watch_direction")
                submitted = st.form_submit_button("儲存提醒")
            if submitted:
                _set_subscription(account,(ticker,fast,slow,direction),True)
                st.rerun()
        except (ValueError,ServiceReadError) as error:
            st.warning(failure_message(error,"請核對股票代碼、均線週期與提醒名額。"))


def render_strategy_watch_alert(account, event_key):
    try:
        prefix,_,key = event_key.partition(":")
        if prefix!="strategy-watch":
            raise ValueError()
        alert = request_simulation_rpc(account,"gvi_strategy_watch_alert",{"p_alert":str(UUID(key))})
        evidence = alert["evidence"]
        if evidence["version"]!="1":
            raise ValueError()
        symbol,fast,slow,direction = (alert[field] for field in RULE_FIELDS)
        day = date.fromisoformat(alert["trading_day"])
        comparison = []
        for title,suffix in (("上一交易日","before"),("訊號日","now")):
            amounts = tuple(Decimal(str(evidence[f"{name}_{suffix}"])) for name in ("fast","slow"))
            if any(not number.is_finite() or number<=0 for number in amounts):
                raise ValueError()
            comparison.append({"時點":title,f"MA{fast}":format(amounts[0].normalize(),"f"),
                                f"MA{slow}":format(amounts[1].normalize(),"f")})
        title = _description((symbol,fast,slow,direction))
        source = alert["source"]
    except (ArithmeticError,KeyError,TypeError,ValueError,ServiceReadError) as error:
        st.warning(failure_message(error,"目前無法讀取這筆均線提醒的原始證據。"))
        return

    st.text(f"{day.isoformat()} · {title}")
    st.dataframe(comparison,hide_index=True,width="stretch")
    st.caption(f"{source} · 訊號日收盤後確認")
