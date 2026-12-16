"""Directly reported book values; bounded official reads by report category."""

import csv
import json
from datetime import datetime
from io import StringIO
from time import monotonic

import requests

from .market_source_diagnostics import source_failure_kind
from .taiwan_financials import SOURCES, StatementSource, SYMBOL, read_taiwan_statement
from .official_close import TAIPEI


FEEDS = {
    "TW": ("TWSE 一般業資產負債表", "https://mopsfin.twse.com.tw/opendata/t187ap07_L_ci.csv"),
    "TWO": ("TPEx 一般業資產負債表", "https://mopsfin.twse.com.tw/opendata/t187ap07_O_ci.csv"),
}
# Explicitly cross-checked against the corresponding official table; do not
# guess an industry from a numerical code or probe every category per stock.
TW_VERIFIED_CATEGORIES = {
    "2207.TW": "diversified",
    **{f"{code}.TW": "financial_holding" for code in (
        "2880", "2881", "2882", "2883", "2884", "2885", "2886",
        "2887", "2889", "2890", "2891", "2892", "5880",
    )},
}
TW_CATEGORY_FEEDS = {
    "diversified": ("TWSE 異業資產負債表 OpenAPI",
                    "https://openapi.twse.com.tw/v1/opendata/t187ap07_L_mim"),
    "financial_holding": ("TWSE 金控業資產負債表 OpenAPI",
                          "https://openapi.twse.com.tw/v1/opendata/t187ap07_L_fh"),
}
HEADERS = ("公司代號", "出表日期", "年度", "季別", "每股參考淨值")


def _payload(url, fetch):
    budget = monotonic() + 5
    with fetch(url, timeout=(2, 2), allow_redirects=False, stream=True) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Unexpected report status")
        payload = bytearray()
        for chunk in response.iter_content(chunk_size=32768):
            payload += chunk
            if monotonic() > budget:
                raise TimeoutError()
            if len(payload) > 4_000_000:
                raise ValueError("Unexpected report size")
    return payload.decode("utf-8-sig")


def _listed_rows(url, fetch, *, via_json=False):
    payload = _payload(url, fetch)
    if via_json:
        reader = json.loads(payload)
        if not isinstance(reader, list):
            raise ValueError("Unexpected report shape")
    else:
        reader = csv.DictReader(StringIO(payload, newline=""), strict=True)
    if not via_json and (not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames)
                         or not all(field in reader.fieldnames for field in HEADERS)):
        raise ValueError("Unexpected report headers")
    rows = {}
    for row in reader:
        if not isinstance(row, dict) or None in row or any(key not in row for key in HEADERS):
            raise ValueError("Unexpected report row")
        rows.setdefault(str(row[HEADERS[0]]).strip(), []).append(row)
    if not rows:
        raise ValueError("Empty report")
    return rows


class TaiwanRadarBooks:
    def __init__(self, fetch=None, clock=None):
        self.fetch = requests.get if fetch is None else fetch
        self.clock = (lambda: datetime.now(TAIPEI)) if clock is None else clock
        self.markets = {}

    def read(self, symbol, bar_day, report_issue=None):
        if not SYMBOL.fullmatch(symbol):
            return None, "不適用官方一般業個股報表"
        market = symbol.rsplit(".", 1)[1]
        category = TW_VERIFIED_CATEGORIES.get(symbol)
        cache_key = (market, category)
        source_name, url = TW_CATEGORY_FEEDS[category] if category is not None else FEEDS[market]
        if bar_day is None:
            return None, f"{source_name}：價格日期不明，無法核對與財報時序"
        if cache_key not in self.markets:
            # Prefer the official JSON route whose general-industry schema has
            # been verified on TWSE. TPEx retains the documented CSV route;
            # the TPEx JSON contract could not be verified from this host.
            routes = [(source_name, url, category is not None)]
            if market == "TW" and category is None:
                routes.insert(0, (f"{source_name} OpenAPI", SOURCES["twse_balance"].url, True))
            for name, route, via_json in routes:
                try:
                    payload = _listed_rows(route, self.fetch, via_json=via_json)
                    self.markets[cache_key] = payload, self.clock(), None, name, route
                    break
                except (ValueError, csv.Error):
                    failure = "回應格式不符"
                except (requests.RequestException, TimeoutError) as error:
                    failure = source_failure_kind(error)
                self.markets[cache_key] = None, None, failure, name, route
        rows, observed, failure, source_name, url = self.markets[cache_key]
        if failure:
            if report_issue is not None:
                report_issue(source_name, failure)
            return None, f"{source_name}：{failure}"
        matches = rows.get(symbol.split(".")[0])
        if not matches:
            return None, f"{source_name}：未列此代號" + ("（僅一般業）" if category is None else "")
        try:
            # Use the existing ROC-date/quarter and number parser. Both catalog
            # CSVs have the same headers, unlike the exchange JSON APIs.
            source = StatementSource(market, "balance", url, HEADERS[:4], HEADERS[4:])
            observation = read_taiwan_statement(source, symbol, matches, observed)
        except ValueError:
            if report_issue is not None:
                report_issue(source_name, "回應格式不符")
            return None, f"{source_name}：會計期間、出表日期或重複列無法核對"
        if observation is None:
            return None, f"{source_name}：每股參考淨值空白或無法解析"
        detail = f"{source_name} {observation.year} Q{observation.quarter}（出表 {observation.table_date}）"
        value = dict(observation.values)[HEADERS[4]]
        if observation.table_date > bar_day:
            return None, f"{detail}晚於價格日期 {bar_day}，不回填至過去"
        if value is None or value <= 0:
            return None, f"{detail}：沒有正值每股參考淨值"
        return float(value), detail
