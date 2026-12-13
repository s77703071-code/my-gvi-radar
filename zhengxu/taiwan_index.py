"""Verified TWSE daily bars and turnover for the workbench TAIEX."""

from datetime import time

import pandas as pd
import requests

from .asset_state import ledger_number
from .official_close import TAIPEI, _roc_date


TAIEX_SOURCE = "臺灣證券交易所盤後日線"
OHLC_URL = "https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST"
VOLUME_URL = "https://www.twse.com.tw/exchangeReport/FMTQIK"
OHLC_FIELDS = {"Open":"開盤指數", "High":"最高指數", "Low":"最低指數", "Close":"收盤指數"}
VOLUME_FIELDS = {"Close":"發行量加權股價指數", "Volume":"成交股數"}


def _read_month(url, month, fields, request):
    response = request(url, params={"date": month.strftime("%Y%m%d"), "response": "json"}, timeout=8)
    response.raise_for_status()
    report = response.json()
    if report.get("stat") == "很抱歉，沒有符合條件的資料!":
        return {}
    if report.get("stat") != "OK":
        raise ValueError("證交所未回傳可核對的指數報表。")
    header = report["fields"]
    date_column = header.index("日期")
    columns = {key: header.index(label) for key, label in fields.items()}
    rows = {}
    for raw in report["data"]:
        day = _roc_date(raw[date_column])
        if day in rows or day.replace(day=1) != month:
            raise ValueError("證交所指數報表的交易日重複或月份不符。")
        values = {key: ledger_number(str(raw[column]).replace(",", "")) for key, column in columns.items()}
        if any(value is None or value < 0 or (key != "Volume" and value == 0)
               for key, value in values.items()):
            raise ValueError("證交所指數報表含缺漏或無效數值。")
        rows[day] = values
    return rows


def read_taiex_history(*, now=None, request=requests.get):
    checked = pd.Timestamp.now(tz=TAIPEI) if now is None else pd.Timestamp(now).tz_convert(TAIPEI)
    window = checked - pd.DateOffset(months=1)
    last_day = checked.date() if checked.time() >= time(13, 30) else (checked - pd.Timedelta(days=1)).date()
    rows = {}
    unconfirmed = set()
    for month in pd.date_range(window.date().replace(day=1), checked.date().replace(day=1), freq="MS"):
        bars = _read_month(OHLC_URL, month.date(), OHLC_FIELDS, request)
        volume = _read_month(VOLUME_URL, month.date(), VOLUME_FIELDS, request)
        dates = {day for day in bars.keys() | volume.keys() if window.date() <= day <= last_day}
        unconfirmed.update(dates - (bars.keys() & volume.keys()))
        for day in dates & bars.keys() & volume.keys():
            bar = bars[day]
            if (bar["Close"] != volume[day]["Close"]
                    or min(bar["Open"], bar["Close"]) < bar["Low"]
                    or max(bar["Open"], bar["Close"]) > bar["High"]):
                raise ValueError("證交所兩份報表收盤價或指數高低不一致。")
            rows[day] = {**bar, "Volume": volume[day]["Volume"]}
    if not rows:
        return None
    if any(day < max(rows) for day in unconfirmed):
        raise ValueError("證交所兩份報表的歷史交易日不一致。")
    history = pd.DataFrame.from_dict(rows, orient="index", dtype=float).sort_index()
    history.index = pd.DatetimeIndex(history.index)
    history.attrs.update(quote_source=TAIEX_SOURCE, quote_retrieved_at=checked, quote_stale=bool(unconfirmed))
    return history
