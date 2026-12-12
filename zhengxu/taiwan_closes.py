"""Dated regular-session reports from the Taiwan exchanges."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import re
from zoneinfo import ZoneInfo

import requests


TAIPEI = ZoneInfo("Asia/Taipei")
TWSE_DAILY = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
TPEX_DAILY = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes"
EXCHANGES = {"TW": "TWSE 證交所", "TWO": "TPEx 櫃買中心"}
TAIWAN_TICKER = re.compile(r"(?:(?!00[0-9]{3}[KMSC]\.)00[0-9]{2,3}[A-Z]?|[1-9][0-9]{3}[A-Z]?)\.(TW|TWO)")
PRICE = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,8})?")
MISSING_PRICES = {"", "--", "---", "----", "－", "—", "N/A"}


@dataclass(frozen=True)
class TaiwanCloseReport:
    market: str
    trading_day: date
    observed_at: datetime
    closes: dict[str, Decimal]


def eligible_day(observed):
    if observed.tzinfo is None:
        raise ValueError("收盤查詢需要時區")
    local = observed.astimezone(TAIPEI)
    return local.date() - timedelta(days=int(local.time() < time(13, 33)))


def _prices(market, rows):
    closes, seen = {}, set()
    for code, raw_price, raw_volume in rows:
        symbol = f"{str(code).strip()}.{market}"
        if not TAIWAN_TICKER.fullmatch(symbol):
            continue
        if symbol in seen:
            raise ValueError("官方盤後資料含重複標的")
        seen.add(symbol)
        price = str(raw_price).strip()
        volume = str(raw_volume).strip()
        if price in MISSING_PRICES or volume in MISSING_PRICES:
            continue
        if not PRICE.fullmatch(price) or not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", volume):
            raise ValueError("官方盤後成交量或收盤價格格式已變更")
        amount = Decimal(price.replace(",", ""))
        if amount > 0 and int(volume.replace(",", "")) > 0:
            closes[symbol] = amount
    return closes


def _parse_twse(day, report):
    if not isinstance(report, dict):
        raise ValueError("官方盤後回應格式已變更")
    stat = report.get("stat")
    if stat in ("很抱歉，沒有符合條件的資料!", "很抱歉，沒有符合條件的資料！"):
        return {}
    if stat != "OK" or report.get("date") != day.strftime("%Y%m%d"):
        raise ValueError("官方盤後交易日或狀態不符")
    fields_to_find = ("證券代號", "收盤價", "成交股數")
    tables = report.get("tables")
    if not isinstance(tables, list):
        raise ValueError("官方盤後資料缺少報表")
    matching = []
    for table in tables:
        if not isinstance(table, dict) or not isinstance(table.get("fields"), list):
            continue
        fields = table["fields"]
        if all(fields.count(field) == 1 for field in fields_to_find):
            matching.append((table, tuple(fields.index(field) for field in fields_to_find)))
    if len(matching) != 1:
        raise ValueError("官方盤後資料缺少可辨識的收盤欄位")

    table, (symbol_idx, price_idx, volume_idx) = matching[0]
    rows = table.get("data")
    if not isinstance(rows, list) or any(not isinstance(row, list) or len(row) != len(table["fields"]) for row in rows):
        raise ValueError("官方盤後資料明細格式已變更")
    return _prices("TW", ((row[symbol_idx], row[price_idx], row[volume_idx]) for row in rows))


def _get(url, params=None):
    response = requests.get(url, params=params, timeout=(4, 9), allow_redirects=False)
    if response.status_code != 200:
        response.raise_for_status()
        raise ValueError("官方盤後來源暫時無法取得")
    return response.json()


def fetch_twse(day, *, now=None):
    requested_at = datetime.now(TAIPEI) if now is None else now
    if day > eligible_day(requested_at):
        raise ValueError("指定交易日尚未達盤後查詢時間")
    data = _get(TWSE_DAILY, {"date": day.strftime("%Y%m%d"), "type": "ALLBUT0999", "response": "json"})
    observed = datetime.now(TAIPEI) if now is None else requested_at.astimezone(TAIPEI)
    return TaiwanCloseReport("TW", day, observed, _parse_twse(day, data))


def fetch_tpex(*, now=None):
    requested_at = datetime.now(TAIPEI) if now is None else now
    data = _get(TPEX_DAILY)
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise ValueError("櫃買中心盤後報表格式已變更")
    if not data:
        return None
    dates = {row.get("Date") for row in data}
    if len(dates) != 1:
        raise ValueError("櫃買中心盤後報表含不同交易日")
    value = dates.pop()
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{7}", value):
        raise ValueError("櫃買中心盤後交易日格式已變更")
    day = date(1911 + int(value[:3]), int(value[3:5]), int(value[5:]))
    if day > eligible_day(requested_at):
        raise ValueError("櫃買中心盤後交易日尚待確認")
    observed = datetime.now(TAIPEI) if now is None else requested_at.astimezone(TAIPEI)
    closes = _prices("TWO", ((row.get("SecuritiesCompanyCode"), row.get("Close"), row.get("TradingShares")) for row in data))
    return TaiwanCloseReport("TWO", day, observed, closes)


def latest_reports(market, *, now=None):
    if market == "TWO":
        report = fetch_tpex(now=now)
        if report is not None:
            yield report
        return
    if market != "TW":
        raise ValueError("未支援的交易市場")
    observed = now if now is not None else datetime.now(TAIPEI)
    latest = eligible_day(observed)
    for days_ago in range(8):
        day = latest - timedelta(days=days_ago)
        if day.weekday() < 5:
            yield fetch_twse(day, now=now)
