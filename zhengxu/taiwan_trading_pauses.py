"""Use TWSE historical pause intervals when exact intraday fills are unavailable."""

from dataclasses import dataclass
from datetime import date, datetime, time
import re

import requests


SOURCE = "https://www.twse.com.tw/rwd/zh/afterTrading/TWTAWU"
FIRST_DAY = date(2011, 10, 3)
FIELDS = ["編號", "證券代號", "證券名稱", "暫停交易日期", "暫停交易時間", "恢復交易日期", "恢復交易時間"]


@dataclass(frozen=True)
class TradingPause:
    start: datetime
    resume: datetime | None


def _roc_day(day):
    return f"{day.year - 1911:03d}/{day.month:02d}/{day.day:02d}"


def _timestamp(day, clock):
    y, m, d = map(int, day.strip().split("/"))
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", clock.strip())
    if not match:
        raise ValueError("停牌紀錄的時間格式無法核對。")
    hh, mm, ss = (int(part or 0) for part in match.groups())
    return datetime(y + 1911, m, d, hh, mm, ss)


def parse_twse_pauses(document, ticker, through):
    code = ticker.removesuffix(".TW")
    title = f"暫停交易證券 查詢範圍：證券 期間：{_roc_day(FIRST_DAY)} 到 {_roc_day(through)}"
    if not isinstance(document, dict) or document.get("title") != title:
        raise ValueError("證交所停牌報表查詢期間無法核對。")
    if document.get("stat") == "很抱歉，沒有符合條件的資料!" and document.get("data") in (None, []):
        return ()
    params = document.get("params")
    if (document.get("stat") != "OK" or document.get("fields") != FIELDS
            or not isinstance(params, dict) or params.get("stockNo") != code
            or not isinstance(document.get("data"), list) or not document["data"]):
        raise ValueError("證交所停牌報表的標的或欄位無法核對。")
    intervals = set()
    for row in document["data"]:
        if (not isinstance(row, list) or len(row)!=7 or row[1]!=code
                or not all(isinstance(value, str) for value in row[3:])):
            raise ValueError("證交所停牌明細欄位無法核對。")
        started = _timestamp(row[3], row[4])
        no_resume = row[5].strip() in ("", "--") and row[6].strip() in ("", "--")
        resume = None if no_resume else _timestamp(row[5], row[6])
        if not FIRST_DAY <= started.date() <= through or (resume is not None and resume <= started):
            raise ValueError("停牌或恢復交易日期順序無法核對。")
        intervals.add(TradingPause(started, resume))
    return tuple(sorted(intervals, key=lambda item: (item.start, item.resume or datetime.max)))


def read_twse_pauses(ticker, start, through):
    if not re.fullmatch(r"[0-9]{4}\.TW", ticker) or start < FIRST_DAY or through < start:
        raise ValueError("歷史停牌驗證適用於 2011 年 10 月 3 日起的證交所上市普通股。")
    try:
        response = requests.get(SOURCE, timeout=(3, 8), allow_redirects=False, params={
            "response": "json", "querytype": "1", "stockNo": ticker[:-3],
            "startDate": FIRST_DAY.strftime("%Y%m%d"), "endDate": through.strftime("%Y%m%d"),
        })
        if response.status_code != 200:
            raise ValueError("TWSE pause response was unsuccessful")
        pauses = parse_twse_pauses(response.json(), ticker, through)
    except (requests.RequestException, ValueError) as error:
        raise ValueError("證交所歷史停牌資料暫時無法核對，已停止這次停牌成交試算。") from error
    return tuple(item for item in pauses if item.resume is None or item.resume.date() >= start)


def classify_pause_days(pauses, sessions):
    full, partial = set(), set()
    for day in sessions:
        opening = datetime.combine(day, time(9))
        closing = datetime.combine(day, time(13, 30))
        active = [(item.start, item.resume or datetime.max) for item in pauses
                  if item.start <= closing and (item.resume is None or item.resume >= opening)]
        if not active:
            continue
        # Adjacent pause intervals can jointly cover the whole session.
        covered = opening
        for start, end in sorted(active):
            if start > covered:
                break
            covered = max(covered, end)
        if covered > closing:
            full.add(day)
        else:
            partial.add(day)
    return full, partial
