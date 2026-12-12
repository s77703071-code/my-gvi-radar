"""Show licensed US official close evidence and preserve the last verified value."""

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

import requests
import streamlit as st

from .foundation import AccountScope, ServiceReadError
from .simulation_api import request_simulation_rpc
from .us_closes import MARKETS, NEW_YORK, MassiveCloseClient, UsClose, UsCloseMissing, configured_key, recent_sessions


def _shared_close(account, symbol, now):
    if not account or AccountScope.from_session(account).cloud_id is None:
        return None
    try:
        row = request_simulation_rpc(account, "gvi_read_us_official_close", {"p_symbol":symbol})
        if (not isinstance(row,dict) or row.get("symbol") != symbol or row.get("market") not in MARKETS
                or row.get("currency") != "USD" or row.get("source") != "Massive"):
            return None
        quote = UsClose(symbol, date.fromisoformat(row["trading_day"]), row["market"], Decimal(row["price"]),
                        int(row["sip_ns"]), datetime.fromisoformat(row["observed_at"]))
        if (not quote.price.is_finite() or quote.price<=0 or quote.retrieved_at.tzinfo is None
                or quote.reported_at>quote.retrieved_at or quote.retrieved_at>now
                or quote.reported_at.astimezone(NEW_YORK).date()!=quote.trading_day):
            return None
        return quote
    except (ServiceReadError, ValueError, RuntimeError, KeyError, TypeError, InvalidOperation, OverflowError):
        return None


def read_us_close(account, symbol, *, prior=None, manual=False, now=None):
    now = datetime.now(timezone.utc) if now is None else now
    shared = _shared_close(account, symbol, now)
    previous = max(filter(None,(prior,shared)), key=lambda q: (q.trading_day,q.retrieved_at), default=None)
    try:
        sessions = recent_sessions(now)
        if not sessions:
            return previous, "暫無可核對的紐約交易時段"
        if not manual and shared and shared.trading_day == sessions[0][0]:
            return previous, None
        key = configured_key()
        if not key:
            return previous, "尚無可用的美股正式收盤發布來源"
        client = MassiveCloseClient(key)
        try:
            latest = client.read_session(symbol,now,sessions[0])
        except UsCloseMissing as error:
            if previous is None and len(sessions)>1:
                try:
                    previous = client.read_session(symbol,now,sessions[1])
                except UsCloseMissing:
                    pass
            return previous, str(error)
        return latest, None
    except requests.RequestException:
        return previous, "美股正式收盤來源暫時無法取得"
    except ImportError:
        return previous, "暫時無法讀取紐約交易日曆"
    except ValueError as error:
        return previous, str(error)


def render_us_official_close(symbol, account):
    key = f"official_close_us_{symbol}"
    st.markdown("#### 美股正式收盤價")
    refresh = st.button("手動刷新正式收盤價", key=f"{key}_refresh")
    if key not in st.session_state or refresh:
        prior = st.session_state.get(key, (None,None))[0]
        st.session_state[key] = read_us_close(account,symbol,prior=prior,manual=refresh)
    quote, error = st.session_state[key]
    if quote is None:
        st.info(error or "目前沒有可核對的美股正式收盤價。")
        return
    st.metric(f"{symbol} 正式收盤價", f"US$ {quote.price:,.2f}")
    reported = quote.reported_at.astimezone(NEW_YORK)
    observed = quote.retrieved_at.astimezone(NEW_YORK)
    st.caption(f"{MARKETS[quote.market]} · Massive · 紐約交易日 {quote.trading_day:%Y-%m-%d} · "
               f"收盤標記 {reported:%H:%M:%S} · 查核 {observed:%Y-%m-%d %H:%M:%S %Z}")
    if error:
        st.warning(f"{error}。顯示最後有效收盤價。")
