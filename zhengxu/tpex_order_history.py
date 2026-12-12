"""Build an upper/lower price-band replay from dated TPEx closing reports."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
from time import monotonic

import numpy as np
import pandas as pd
import requests

from .backtest_actions import OHLCV, read_yahoo_action_history
from .backtest_execution import NUMBER, validate_price_limits
from .taiwan_price_limits import EXTREME_BOUNDS
from .tpex_listing_notice import TpexListingNotice, read_tpex_listing_notice
from .tpex_market_sessions import HOST, read_tpex_index


DAILY_QUOTES = HOST + "afterTrading/dailyQuotes"
QUOTE_PAGE = "https://www.tpex.org.tw/zh-tw/mainboard/trading/info/pricing.html"
FIELDS = (
    "代號","名稱","收盤","漲跌","開盤","最高","最低","均價","成交股數","成交金額(元)","成交筆數",
    "最後買價","最後買量(張數)","最後賣價","最後賣量(張數)","發行股數","次日 參考價","次日 漲停價","次日 跌停價",
)
OLD_FIELDS = tuple(field.replace("量(張數)","量(千股)") for field in FIELDS)


@dataclass(frozen=True)
class TpexOrderHistory:
    prices: pd.DataFrame
    bounds: tuple
    previous_sessions: tuple
    no_trade: tuple
    observed_at: datetime
    fingerprint: str
    dividend_markers: tuple[date, ...] = ()
    vendor_dividends: tuple[tuple[date, Decimal], ...] = ()
    listing_notice: TpexListingNotice | None = None


def _number(raw):
    if not isinstance(raw, str) or not NUMBER.fullmatch(raw.strip()):
        raise ValueError("櫃買中心報表有缺漏或無效的數值。")
    return Decimal(raw.replace(",", "").strip())


def _quote_row(document, day, code, *, allow_absent=False):
    if (not isinstance(document, dict) or document.get("stat") != "ok"
            or document.get("date") != day.strftime("%Y%m%d") or not isinstance(document.get("tables"), list)):
        raise ValueError(f"櫃買中心報表日期與 {day} 不符。")
    tables = [table for table in document["tables"]
              if isinstance(table, dict) and table.get("title") == "上櫃股票行情"]
    local_day = f"{day.year-1911:03d}/{day.month:02d}/{day.day:02d}"
    if len(tables)!=1 or tables[0].get("date") not in (local_day,local_day.lstrip("0")):
        raise ValueError(f"{day} 缺少唯一且同日的上櫃股票行情。")
    table, = tables
    data = table.get("data")
    if (tuple(table.get("fields") or ()) not in (FIELDS, OLD_FIELDS) or not isinstance(data, list)
            or not 1 <= len(data) <= 30000 or table.get("totalCount") != len(data)):
        raise ValueError(f"{day} 上櫃股票行情欄位或筆數不符。")
    matches = [row for row in data if isinstance(row, list) and row and row[0]==code]
    if not matches and allow_absent:
        return None
    if len(matches)!=1 or len(matches[0])!=len(FIELDS):
        raise ValueError(f"{day} 未取得唯一符合 {code} 的上櫃證券。")
    return matches[0]


def _prices(row):
    volume, trades = _number(row[8]), _number(row[10])
    price_cells = [row[i] for i in (4,5,6,2)]
    if volume==trades==0 and all(isinstance(value,str) and value.strip()=="---" for value in price_cells):
        return None
    opened, high, low, closed = map(_number,price_cells)
    if (not 0 < low <= min(opened,closed) <= max(opened,closed) <= high
            or not volume>0 or not trades>0 or volume%1 or trades%1):
        raise ValueError("上櫃股票日線、數量或無成交狀態無法核對。")
    return tuple(float(value) for value in (opened,high,low,closed,volume))


def _next_bounds(row, prior, *, unbounded=False):
    basis, upper, lower = map(_number,row[-3:])
    if unbounded and (upper, lower) == EXTREME_BOUNDS:
        return None, None
    if unbounded or not (0 < lower < upper and lower <= basis <= upper) or (upper, lower) == EXTREME_BOUNDS:
        raise ValueError(f"{prior} 未提供可核對的次日標準漲跌停價。")
    return upper, lower


def read_tpex_close_row(day, code, *, fetch=None, allow_absent=False):
    try:
        reply = (fetch or requests.get)(DAILY_QUOTES,
            params={"date":day.strftime("%Y/%m/%d"),"type":"DailyClose","response":"json"},
            timeout=(3,8),allow_redirects=False,
        )
        if reply.status_code!=200:
            raise ValueError("TPEx daily report unsuccessful")
        document = reply.json()
    except (requests.RequestException,ValueError) as error:
        raise ValueError(f"{day} 無法取得櫃買逐日行情。") from error
    return _quote_row(document,day,code,allow_absent=allow_absent)


def read_tpex_order_history(ticker, start, end, *, fetch=None, read_index=read_tpex_index,
                            read_actions=read_yahoo_action_history, monotonic_clock=monotonic,
                            listing_notice_number=None):
    if not re.fullmatch(r"[0-9]{4}\.TWO", ticker):
        raise ValueError("整張委託驗證限定適用標準交易單位的上櫃普通股。")
    first,last = pd.Timestamp(start).date(),pd.Timestamp(end).date()
    if not 1<=len(pd.period_range(first,last,freq="M"))<=6:
        raise ValueError("上櫃整張歷史資料一次最多核對六個月份。")
    market, sources = read_index(first-timedelta(days=31),last)
    days = tuple(market.index.date)
    if not days or list(days)!=sorted(set(days)):
        raise ValueError("上櫃市場日曆順序或日期無法核對。")
    selected = tuple((prior,day) for prior,day in zip(days,days[1:]) if first<=day<=last)
    if not selected or days[0]>=first:
        raise ValueError("無法核對指定期間與首個交易日的官方前一交易日。")

    deadline = monotonic_clock() + 45
    rows, bounds, previous, no_trade, evidence, dividend_markers = {}, [], [], [], [], []
    with requests.Session() as client:
        request = fetch or client.get
        notice = None
        unbounded_days = ()
        if listing_notice_number:
            notice = read_tpex_listing_notice(listing_notice_number,ticker[:-4],fetch=request)
            if notice.first_day not in days:
                raise ValueError("初次掛牌日不在可核對的市場日曆內。")
            listing_index = days.index(notice.first_day)
            unbounded_days = days[listing_index:listing_index + 5]
            if selected[0][1] < notice.first_day:
                raise ValueError("使用初次掛牌公告時，試算期間需從掛牌日或之後開始。")

        def read(day, *, allow_absent=False):
            if monotonic_clock()>=deadline:
                raise ValueError("取得櫃買逐日資料逾時，請縮短日期範圍。")
            return read_tpex_close_row(day,ticker[:-4],fetch=request,allow_absent=allow_absent)

        begins_at_listing = notice is not None and selected[0][1] == notice.first_day
        prior_row = read(selected[0][0],allow_absent=begins_at_listing)
        if begins_at_listing and prior_row is not None:
            raise ValueError("初次掛牌公告與前一日已有的上櫃行情不一致。")
        for prior,day in selected:
            row = read(day)
            if isinstance(row[3],str) and row[3].strip()=="除息":
                dividend_markers.append(day)
            prices = _prices(row)
            if prices:
                day_bounds = (None, None) if prior_row is None else _next_bounds(
                    prior_row, prior, unbounded=day in unbounded_days,
                )
                rows[day] = prices
                bounds.append(day_bounds)
                previous.append(prior if prior_row is not None else None)
            else:
                no_trade.append(day)
            evidence.append([day.isoformat(),prior.isoformat(),prior_row[-3:] if prior_row is not None else None,row])
            prior_row = row
    frame = pd.DataFrame.from_dict(rows,orient="index",columns=OHLCV)
    frame.index = pd.DatetimeIndex(frame.index)
    if len(frame)<2:
        raise ValueError("上櫃整張委託試算至少需要兩個有成交的交易日。")
    validate_price_limits(frame,bounds,exchange="櫃買中心")
    events = read_actions(ticker,frame.index,"TWD",equity_only=True,paused_dates=tuple(no_trade))
    if (events["Stock Splits"]>0).any():
        raise ValueError("此期間有股票分割或併股，需另行核對股數與價格。")
    normalized = frame[list(OHLCV[:4])].div(events[list(OHLCV[:4])]).to_numpy()
    if not np.allclose(normalized,normalized[0,3],rtol=0.001,atol=1e-6):
        raise ValueError("櫃買原始成交價與公司事件資料的價格基準不一致。")
    payload = [ticker, [report.sha256 for report in sources], evidence]
    if notice is not None:
        payload.append([notice.source, notice.fingerprint, notice.first_day.isoformat()])
    fingerprint = sha256(json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    vendor_dividends = tuple((day,Decimal(str(amount))) for day,amount in zip(frame.index.date,events["Dividends"],strict=True)
                             if amount>0)
    return TpexOrderHistory(frame,tuple(bounds),tuple(previous),tuple(no_trade),datetime.now(timezone.utc),fingerprint,
                            tuple(dividend_markers),vendor_dividends,notice)
