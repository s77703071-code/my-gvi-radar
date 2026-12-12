"""Read dated stock trading suspensions from the TPEx historical bulletin."""

from datetime import date
import re

import requests

from .taiwan_trading_pauses import TradingPause, _timestamp
from .tpex_market_sessions import HOST


SOURCE = HOST + "bulletin/sprcHis"
FIRST_DAY = date(2021, 1, 1)
FIELDS = [
    "編號", "有價證券類別", "有價證券代號", "有價證券名稱",
    "暫停交易日期", "暫停交易時間", "恢復交易日期", "恢復交易時間",
]


def _read_stamp(day, clock, year):
    if (day, clock) == ("-", "-"):
        return None
    if not isinstance(day, str) or not re.fullmatch(r"\d{2,3}/\d{2}/\d{2}", day) or not isinstance(clock, str):
        raise ValueError("櫃買中心停復牌報表日期或時間無法核對。")
    stamp = _timestamp(day, clock)
    if stamp.year != year:
        raise ValueError("櫃買中心停復牌明細年份與報表不一致。")
    return stamp


def parse_tpex_pause_events(document, code, year):
    if not isinstance(document, dict) or document.get("stat") != "ok" or document.get("date") != str(year):
        raise ValueError("櫃買中心停復牌報表年份無法核對。")
    tables = document.get("tables")
    if not isinstance(tables, list) or len(tables) != 1:
        raise ValueError("缺少唯一的櫃買中心停復牌報表。")
    table = tables[0]
    if not isinstance(table, dict):
        raise ValueError("櫃買中心停復牌報表格式不符。")
    rows = table.get("data")
    if (table.get("date") != str(year) or table.get("fields") != FIELDS
            or not isinstance(rows, list) or len(rows) != table.get("totalCount")):
        raise ValueError("櫃買中心停復牌報表欄位或筆數不符。")
    events = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(FIELDS) or row[1] != "上櫃股票":
            raise ValueError("櫃買中心停復牌明細的證券類別或欄位不符。")
        if row[2] != code:
            continue
        pause, resume = _read_stamp(*row[4:6], year), _read_stamp(*row[6:8], year)
        if pause is None and resume is None:
            raise ValueError("櫃買中心停復牌明細缺少有效時點。")
        if pause is not None:
            events.append((pause, True))
        if resume is not None:
            events.append((resume, False))
    return tuple(sorted(events))


def read_tpex_pauses(ticker, start, through, *, fetch=None):
    if not re.fullmatch(r"[0-9]{4}\.TWO", ticker) or start < FIRST_DAY or through < start:
        raise ValueError("櫃買歷史停牌核對適用於 2021 年起的上櫃普通股。")
    events = []
    code = ticker.removesuffix(".TWO")
    try:
        for year in range(start.year - 1, through.year + 1):
            reply = (fetch or requests.get)(
                SOURCE, params={"date": year, "cate": "1", "response": "json"},
                timeout=(3, 8), allow_redirects=False,
            )
            if reply.status_code != 200:
                raise ValueError("TPEx suspension report unsuccessful")
            events.extend(parse_tpex_pause_events(reply.json(), code, year))
    except (requests.RequestException, ValueError) as error:
        raise ValueError("櫃買中心歷史停復牌報表暫時無法核對。") from error
    intervals = []
    pending = None
    for stamp, starts in sorted(set(events)):
        if starts:
            if pending is not None:
                raise ValueError("上櫃歷史停復牌紀錄有未配對的暫停日期。")
            pending = stamp
        elif pending is not None and stamp > pending:
            if stamp.date() >= start and pending.date() <= through:
                intervals.append(TradingPause(pending, stamp))
            pending = None
        elif stamp.date() >= start:
            raise ValueError("上櫃歷史停復牌紀錄有未配對的恢復日期。")
    if pending is not None and pending.date() <= through:
        intervals.append(TradingPause(pending, None))
    return tuple(intervals)
