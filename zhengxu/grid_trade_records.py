"""Private manual grid history. It does not settle, match lots or submit orders."""

from datetime import date, datetime
from decimal import Decimal
import re
from uuid import UUID, uuid4

import streamlit as st

from .foundation import AccountScope, ServiceReadError, feature_enabled
from .official_close import TAIPEI
from .research_journal import research_table_request

FEATURE = "GVI_GRID_TRADE_RECORDS"
LABEL = "使用者網格交易紀錄"
TABLE = "gvi_grid_trade_records"
FIELDS = ("trade_day", "symbol", "mode", "side", "currency", "grid_level", "shares", "price", "fee_tax", "note")
COLUMNS = ",".join(("user_id", "record_id", *FIELDS))
PAGE_SIZE = 30
PREFIX = "grid_trade_records:"
MODE = {"manual": "實際成交（手動登記）", "simulation": "模擬成交"}
SIDE = {"buy": "買進", "sell": "賣出"}


def grid_record_scope(account):
    if feature_enabled(FEATURE):
        try:
            scope = AccountScope.from_session(account)
            if scope.cloud_id and isinstance(account.get("access_token"), str) and account["access_token"].strip():
                return scope
        except ValueError:
            pass
    return None


def _money(value, digits, minimum=0):
    number = str(value).strip()
    if not re.fullmatch(rf"[0-9]{{1,9}}(?:\.[0-9]{{1,{digits}}})?", number):
        raise ValueError(f"金額須輸入非負數，最多 {digits} 位小數；不會自動四捨五入。")
    result = Decimal(number)
    if result < minimum:
        raise ValueError("成交價與網格價（若填）必須大於零。")
    return format(result.normalize(), "f")


def record_values(trade_day, symbol, mode, side, currency, grid_level, shares, price, fee_tax, note):
    symbol = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.-]{0,23}", symbol):
        raise ValueError("請輸入完整股票代碼，例如 2603.TW 或 AAPL。")
    if symbol.isdecimal():
        raise ValueError("台股請補上市 .TW 或上櫃 .TWO，以免同檔分開記錄。")
    if mode not in MODE or side not in SIDE or currency not in {"TWD", "USD"}:
        raise ValueError("請選擇有效的成交類型、買賣方向與幣別。")
    if symbol.endswith((".TW", ".TWO")) and currency != "TWD":
        raise ValueError("台股成交請使用新台幣（TWD）。")
    if type(shares) is not int or not 1 <= shares <= 100_000_000:
        raise ValueError("股數須為正整數。")
    if type(trade_day) is not date or trade_day > datetime.now(TAIPEI).date() or trade_day.year < 1900:
        raise ValueError("請輸入有效的成交日期，不可填未來日期。")
    if len(note) > 1000 or "\x00" in note:
        raise ValueError("備註最多 1,000 字，不能包含控制字元；不會截斷。")
    return dict(trade_day=trade_day.isoformat(), symbol=symbol, mode=mode, side=side, currency=currency,
                grid_level=_money(grid_level, 4, Decimal("0.0001")) if grid_level not in (None, "") else None,
                shares=shares, price=_money(price, 4, Decimal("0.0001")), fee_tax=_money(fee_tax, 2), note=note)


def _request(account, *, page=0, record_id=None, values=None):
    scope = grid_record_scope(account)
    if scope is None:
        raise ServiceReadError(403)
    owner = str(scope.cloud_id)
    params = {"select": COLUMNS}
    method, payload = "GET", None
    if values is not None:
        method = "POST"
        payload = {**values, "record_id": record_id, "user_id": owner}
    else:
        params.update(user_id=f"eq.{owner}", order="trade_day.desc,record_id.desc", limit=PAGE_SIZE+1,
                      offset=page*PAGE_SIZE)
        if record_id is not None:
            params.update(record_id=f"eq.{record_id}", offset=0, limit=2)
    response = research_table_request(account, TABLE, method, params=params, payload=payload,
                                      representation=values is not None)
    if response.status_code == 409 and values is not None:
        # A retry after an uncertain response never creates another record.
        rows = _request(account, record_id=record_id)
        if rows != [{"record_id": record_id, **values}]:
            raise ServiceReadError()
        return rows
    else:
        if response.status_code != (201 if values is not None else 200):
            raise ServiceReadError(response.status_code)
        try:
            rows = response.json()
        except ValueError as error:
            raise ServiceReadError() from error
    try:
        if not isinstance(rows, list) or len(rows) > PAGE_SIZE+1:
            raise ValueError()
        normalized = []
        for row in rows:
            if row["user_id"] != owner or str(UUID(row["record_id"])) != row["record_id"]:
                raise ValueError()
            data = [row[field] for field in FIELDS]
            data[0] = date.fromisoformat(data[0])
            normalized.append({"record_id": row["record_id"], **record_values(*data)})
        if values is not None and normalized != [{"record_id": record_id, **values}]:
            raise ValueError()
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ServiceReadError() from error
    return normalized


def render_grid_trade_records(account, stock):
    scope = grid_record_scope(account)
    if scope is None:
        return
    key = f"{PREFIX}{scope.local_id}:{scope.cloud_id}:"
    st.subheader(LABEL)
    st.caption("只記錄你手動登記的實際／模擬成交，不會下單、修改持倉或寫入正式帳本。")
    if st.session_state.pop(key+"saved", False):
        st.success("網格紀錄已儲存。")
    page = st.number_input("網格紀錄頁次", min_value=1, max_value=10000, step=1, key=key+"page")
    try:
        rows = _request(account, page=page-1)
    except ServiceReadError:
        st.warning("暫時無法讀取你的網格紀錄，未開放新增。請重新登入或稍後重試。")
        return
    if rows:
        st.dataframe([{
            "成交日": r["trade_day"], "代碼": r["symbol"], "方向": SIDE[r["side"]], "股數": r["shares"],
            "成交價":r["price"], "類型": MODE[r["mode"]], "幣別": r["currency"],
            "網格價": r["grid_level"], "手續費＋稅":r["fee_tax"], "備註":r["note"],
        } for r in rows[:PAGE_SIZE]], hide_index=True)
        if len(rows) > PAGE_SIZE:
            st.caption("還有下一頁紀錄。")
    else:
        st.info("這一頁沒有網格交易紀錄。")
    pending = st.session_state.get(key+"pending")
    if pending is not None:
        identity, values = pending
        st.warning("上一筆尚未確認寫入。重試會用同一筆識別碼，不會重複登記。")
        st.caption(f"{values['trade_day']}｜{values['symbol']}｜{SIDE[values['side']]} {values['shares']} 股")
        if not st.button("檢查／重試同一筆", key=key+"retry"):
            return
    else:
        generation = st.session_state.get(key+"generation", "initial")
        with st.form(key+generation):
            trade_day = st.date_input("成交日期", value=datetime.now(TAIPEI).date(),
                                      min_value=date(1900,1,1), max_value=datetime.now(TAIPEI).date())
            symbol = st.text_input("股票代碼", value=stock if isinstance(stock,str) else "")
            mode = st.selectbox("成交類型", ("simulation", "manual"), format_func=MODE.__getitem__)
            side = st.selectbox("買賣方向", tuple(SIDE), format_func=SIDE.__getitem__)
            currency = st.selectbox("幣別", ("TWD", "USD"))
            shares = st.number_input("成交股數", min_value=1, max_value=100_000_000, step=1)
            price = st.text_input("每股成交價")
            grid_level = st.text_input("網格價（可空白）")
            fee = st.text_input("手續費＋稅", value="0")
            note = st.text_area("備註（最多 1,000 字）")
            submitted = st.form_submit_button("儲存網格紀錄")
        if not submitted:
            return
        try:
            values = record_values(trade_day,symbol,mode,side,currency,grid_level,shares,price,fee,note)
        except ValueError as error:
            st.warning(str(error))
            return
        identity = str(uuid4())
        st.session_state[key+"pending"] = (identity,values)
    try:
        _request(account, record_id=identity, values=values)
    except ServiceReadError:
        if pending is None:
            st.rerun()
    else:
        st.session_state.pop(key+"pending", None)
        st.session_state[key+"generation"] = uuid4().hex
        st.session_state[key+"saved"] = True
        st.rerun()
