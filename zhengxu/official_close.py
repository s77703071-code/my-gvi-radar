"""Read-only official regular-session closes for the Taiwan pilot symbols."""

from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

import requests
import streamlit as st

from .quote_contract import MarketQuote, QuoteKind, QuoteStatus
from .foundation import AccountScope, ServiceReadError, feature_enabled
from .simulation_api import request_simulation_rpc
from .storage import BASE_DIR
from .taiwan_closes import EXCHANGES, PRICE, TAIWAN_TICKER, eligible_day, latest_reports
from .us_close_view import read_us_close, render_us_official_close
from .us_closes import MARKETS, normalize_symbol

TAIPEI = ZoneInfo("Asia/Taipei")
OFFICIAL_CLOSE_CACHE = Path(BASE_DIR) / "official_close_cache.db"
TWSE_CLOSE = "https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY"
TPEX_CLOSE = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes"
PILOT_SOURCES = {"2330.TW": "TWSE 證交所", "3293.TWO": "TPEx 櫃買中心"}
VIEW_RECHECK_INTERVAL = timedelta(minutes=15)

class OfficialCloseMissing(ValueError):
    pass


@dataclass(frozen=True)
class OfficialClose:
    trading_day: date
    price: Decimal
    retrieved_at: datetime


def _roc_date(value):
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]{3}(?:/[0-9]{2}/[0-9]{2}|[0-9]{4})", text):
        raise ValueError("盤後資料日期格式不符")
    text = text.replace("/", "")
    return date(int(text[:3]) + 1911, int(text[3:5]), int(text[5:]))


def _twse_rows(symbol, reference_day, *, columns=("收盤價",)):
    response = requests.get(
        TWSE_CLOSE, params={"date": reference_day.strftime("%Y%m%d"),
                            "stockNo": symbol, "response": "json"}, timeout=8,
    )
    response.raise_for_status()
    report = response.json()
    if not isinstance(report, dict):
        raise ValueError("證交所盤後格式不符")
    if report.get("stat") in ("很抱歉，沒有符合條件的資料!", "很抱歉，沒有符合條件的資料！"):
        return []
    fields, rows = report.get("fields"), report.get("data")
    if (report.get("stat") != "OK" or not isinstance(fields, list)
            or any(fields.count(name) != 1 for name in ("日期", *columns))
            or not isinstance(rows, list)
            or not re.search(rf"(?<![0-9]){symbol}(?![0-9])", str(report.get("title", "")))):
        raise ValueError("證交所盤後格式或股票代號不符")
    day_column = fields.index("日期")
    values_columns = [fields.index(name) for name in columns]
    result = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(fields):
            raise ValueError("證交所盤後欄位數不符")
        trading_day = _roc_date(row[day_column])
        if (trading_day.year, trading_day.month) != (reference_day.year, reference_day.month):
            raise ValueError("證交所盤後資料月份不符")
        result.append((trading_day, *(row[column] for column in values_columns)))
    return result


def fetch_official_close(ticker, *, now=None):
    if ticker not in PILOT_SOURCES:
        raise ValueError("股票不在本次盤後試行範圍")
    observed = now.astimezone(TAIPEI) if now is not None else datetime.now(TAIPEI)
    last_eligible_day = observed.date()
    if observed.time() < time(13, 33):
        last_eligible_day -= timedelta(days=1)

    code, market = ticker.split(".")
    if market == "TW":
        rows = _twse_rows(code, last_eligible_day)
        if not rows:
            previous_month = last_eligible_day.replace(day=1) - timedelta(days=1)
            rows = _twse_rows(code, previous_month)
    else:
        response = requests.get(TPEX_CLOSE, timeout=8)
        response.raise_for_status()
        table = response.json()
        if not isinstance(table, list):
            raise ValueError("櫃買中心盤後格式不符")
        rows = [
            (_roc_date(row.get("Date")), row.get("Close"))
            for row in table
            if isinstance(row, dict) and str(row.get("SecuritiesCompanyCode", "")).strip() == code
        ]

    if any(day > observed.date() for day, _ in rows):
        raise ValueError("盤後資料出現未來日期")
    eligible = [(day, value) for day, value in rows if day <= last_eligible_day]
    if not eligible:
        raise OfficialCloseMissing("暫無已確認的盤後資料")
    trading_day = max(day for day, _ in eligible)
    values = [value for day, value in eligible if day == trading_day]
    if len(values) != 1:
        raise ValueError("盤後資料同日重複")
    price_text = str(values[0]).strip()
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", price_text):
        raise ValueError("最新資料無有效收盤價")
    price = Decimal(price_text.replace(",", ""))
    if price <= 0:
        raise ValueError("最新資料無有效收盤價")
    return OfficialClose(trading_day, price, datetime.now(TAIPEI) if now is None else observed)


def _decode_cached_close(row):
    if row is None:
        return None
    trading_day, price, retrieved_at = row
    close = OfficialClose(date.fromisoformat(trading_day), Decimal(price),
                          datetime.fromisoformat(retrieved_at))
    if (not close.price.is_finite() or close.price <= 0 or close.retrieved_at.tzinfo is None
            or close.trading_day > close.retrieved_at.astimezone(TAIPEI).date()
            or close.trading_day > datetime.now(TAIPEI).date()):
        raise ValueError("Invalid saved official close")
    return close


def _read_cached_close(ticker):
    if not OFFICIAL_CLOSE_CACHE.exists():
        return None
    database_uri = OFFICIAL_CLOSE_CACHE.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(database_uri, uri=True, timeout=2)) as db:
        row = db.execute(
            "SELECT trading_day, price, retrieved_at FROM official_closes WHERE ticker = ?",
            (ticker,),
        ).fetchone()
    return _decode_cached_close(row)


def _save_cached_close(ticker, close):
    with closing(sqlite3.connect(OFFICIAL_CLOSE_CACHE, timeout=2)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS official_closes (
                ticker TEXT PRIMARY KEY, trading_day TEXT NOT NULL,
                price TEXT NOT NULL, retrieved_at TEXT NOT NULL
            )
        """)
        db.execute("""
            INSERT INTO official_closes (ticker, trading_day, price, retrieved_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(ticker) DO UPDATE SET
                trading_day = excluded.trading_day, price = excluded.price,
                retrieved_at = excluded.retrieved_at
            WHERE (excluded.trading_day, excluded.retrieved_at) >=
                  (official_closes.trading_day, official_closes.retrieved_at)
        """, (ticker, close.trading_day.isoformat(), str(close.price),
              close.retrieved_at.astimezone(TAIPEI).isoformat(timespec="microseconds")))
        row = db.execute(
            "SELECT trading_day, price, retrieved_at FROM official_closes WHERE ticker = ?",
            (ticker,),
        ).fetchone()
        return _decode_cached_close(row)


def _refresh_official_close(ticker, previous, read_close=None):
    cache_warning = None
    try:
        saved = _read_cached_close(ticker)
        previous = max(filter(None, (previous, saved)),
                       key=lambda close: (close.trading_day, close.retrieved_at), default=None)
    except (OSError, sqlite3.Error, ValueError, InvalidOperation):
        cache_warning = "本機收盤快取暫時無法讀取。"

    try:
        close = (read_close or fetch_official_close)(ticker)
    except requests.RequestException:
        return previous, "官方來源暫時無法取得", cache_warning
    except ValueError as error:
        return previous, str(error), cache_warning
    if previous is not None and close.trading_day < previous.trading_day:
        return previous, "來源回傳較早的交易日", cache_warning

    try:
        saved = _save_cached_close(ticker, close)
    except (OSError, sqlite3.Error, ValueError, InvalidOperation):
        return close, None, "收盤價暫時無法寫入本機快取，重啟後可能需重新取得。"
    if saved.trading_day > close.trading_day:
        return saved, "來源回傳較早的交易日", None
    return saved, None, None


def official_close_market_quote(ticker, close, error):
    source = EXCHANGES[ticker.rsplit(".", 1)[-1]]
    if close is None:
        return MarketQuote(ticker, source, QuoteKind.OFFICIAL_CLOSE, QuoteStatus.UNAVAILABLE,
                           currency="TWD")
    status = QuoteStatus.LAST_VALID if error else QuoteStatus.AVAILABLE
    return MarketQuote(ticker, source, QuoteKind.OFFICIAL_CLOSE, status,
                       close.price, close.trading_day, "TWD", close.retrieved_at)


def _read_shared_close(ticker, account):
    if not account or AccountScope.from_session(account).cloud_id is None:
        return None
    try:
        data = request_simulation_rpc(account, "gvi_read_taiwan_official_close", {"p_symbol": ticker})
        if (not isinstance(data, dict) or data.get("symbol") != ticker or data.get("currency") != "TWD"
                or data.get("source") != EXCHANGES[ticker.rsplit(".", 1)[-1]].split()[0]):
            return None
        return _decode_cached_close((data["trading_day"], data["price"], data["observed_at"]))
    except (ValueError, ServiceReadError, RuntimeError, KeyError, TypeError, InvalidOperation):
        return None


def fetch_taiwan_market_close(ticker):
    if not TAIWAN_TICKER.fullmatch(ticker):
        raise ValueError("未支援的台股標的")
    market = ticker.rsplit(".", 1)[-1]
    try:
        for report in latest_reports(market):
            if not report.closes:
                continue
            if ticker not in report.closes:
                raise OfficialCloseMissing("最近交易日未提供此標的有效收盤價")
            return OfficialClose(report.trading_day, report.closes[ticker], report.observed_at)
    except (ValueError, requests.RequestException):
        if market != "TW":
            raise
    if market == "TW":
        # Reconcile one listed stock from the exchange's other report, never from Yahoo.
        observed = datetime.now(TAIPEI)
        cutoff = eligible_day(observed)
        code = ticker.split(".")[0]
        rows = _twse_rows(code, cutoff, columns=("收盤價", "成交股數"))
        if not any(day <= cutoff for day, _, _ in rows):
            last_month = cutoff.replace(day=1) - timedelta(days=1)
            rows += _twse_rows(code, last_month, columns=("收盤價", "成交股數"))
        eligible = [(day, price, volume) for day, price, volume in rows if day <= cutoff]
        if eligible and not any(day > observed.date() for day, _, _ in rows):
            day = max(record[0] for record in eligible)
            matched = [(price, volume) for row_day, price, volume in eligible if row_day == day]
            if len(matched) == 1:
                price, volume = (str(value).strip() for value in matched[0])
                if (PRICE.fullmatch(price)
                        and re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", volume)
                        and Decimal(price.replace(",", "")) > 0 and int(volume.replace(",", "")) > 0):
                    return OfficialClose(day, Decimal(price.replace(",", "")), datetime.now(TAIPEI))
    raise OfficialCloseMissing("暫無可核對的官方盤後收盤價")


def read_taiwan_close(ticker, account, *, expanded, previous=None, refresh=False):
    if expanded:
        shared = _read_shared_close(ticker, account)
        previous = max(filter(None, (previous, shared)),
                       key=lambda close: (close.trading_day, close.retrieved_at), default=None)
        if shared and shared.trading_day == eligible_day(datetime.now(TAIPEI)) and not refresh:
            return previous, None, None
    return _refresh_official_close(ticker, previous, fetch_taiwan_market_close if expanded else None)


def read_official_market_quote(ticker, account, *, refresh=False):
    expanded = feature_enabled("GVI_TAIWAN_MARKET_CLOSES")
    if ticker in PILOT_SOURCES or (expanded and TAIWAN_TICKER.fullmatch(ticker)):
        close, error, _ = read_taiwan_close(ticker, account, expanded=expanded, refresh=refresh)
        return official_close_market_quote(ticker, close, error)
    if feature_enabled("GVI_US_OFFICIAL_CLOSE"):
        try:
            symbol = normalize_symbol(ticker)
        except ValueError:
            pass
        else:
            close, error = read_us_close(account, symbol, manual=refresh)
            if close is None:
                return MarketQuote(ticker, "美股正式收盤資料", QuoteKind.OFFICIAL_CLOSE,
                                   QuoteStatus.UNAVAILABLE, currency="USD")
            status = QuoteStatus.LAST_VALID if error else QuoteStatus.AVAILABLE
            return MarketQuote(ticker, f"{MARKETS[close.market]} · Massive", QuoteKind.OFFICIAL_CLOSE,
                               status, close.price, close.trading_day, "USD", close.retrieved_at,
                               listing_market=close.market, published_at=close.reported_at)
    return MarketQuote(ticker, "正式收盤服務", QuoteKind.OFFICIAL_CLOSE, QuoteStatus.UNAVAILABLE)


def _render_price_basis(chart_quote, ticker, official=None):
    if chart_quote is None or chart_quote.symbol != ticker or chart_quote.as_of is None:
        return
    st.caption(f"圖表來源：{chart_quote.source}｜K 棒資料 {chart_quote.as_of:%Y-%m-%d}"
               + ("｜沿用最後有效資料" if chart_quote.status is QuoteStatus.LAST_VALID else ""))
    chart_day = chart_quote.as_of.date() if isinstance(chart_quote.as_of, datetime) else chart_quote.as_of
    if official is not None and chart_day != official.as_of:
        st.warning("正式盤後收盤與圖表 K 棒的日期不同，兩者不可直接比較；圖表未以正式價格補值。")


def render_official_close(ticker, account=None, *, chart_quote=None):
    if feature_enabled("GVI_US_OFFICIAL_CLOSE"):
        try:
            us_symbol = normalize_symbol(ticker)
        except ValueError:
            pass
        else:
            render_us_official_close(us_symbol, account)
            return
    expanded = feature_enabled("GVI_TAIWAN_MARKET_CLOSES")
    if not TAIWAN_TICKER.fullmatch(ticker):
        return
    if not expanded and ticker not in PILOT_SOURCES:
        st.info(f"{ticker} 正式收盤價未開放：此環境目前只提供 2330.TW、3293.TWO 試行。")
        _render_price_basis(chart_quote, ticker)
        return
    key = f"official_close_{'market' if expanded else 'pilot'}_{ticker}"
    st.markdown("#### 台股正式收盤價" if expanded else "#### 台股正式收盤價｜試行")
    refresh = st.button("手動刷新正式收盤價", key=f"{key}_refresh")
    cached = st.session_state.get(key)
    checked_key = f"{key}_checked_at"
    checked_at = st.session_state.get(checked_key)
    now = datetime.now(TAIPEI)
    if (cached is None or refresh or checked_at is None
            or eligible_day(now) > eligible_day(checked_at) or now - checked_at >= VIEW_RECHECK_INTERVAL):
        previous = cached[0] if cached is not None else None
        st.session_state[key] = read_taiwan_close(ticker, account, expanded=expanded, previous=previous, refresh=refresh)
        st.session_state[checked_key] = now

    close, error, cache_warning = st.session_state[key]
    if cache_warning:
        st.warning(cache_warning)
    quote = official_close_market_quote(ticker, close, error)
    if quote.status is QuoteStatus.UNAVAILABLE:
        st.info(f"正式收盤價資料暫缺 · {quote.source} · {error or '等待發布'}")
        _render_price_basis(chart_quote, ticker)
        return
    st.metric(f"{ticker} 正式收盤價", f"NT$ {quote.price:,.2f}")
    observed = quote.retrieved_at.astimezone(TAIPEI)
    st.caption(f"{quote.source} · 交易日 {quote.as_of:%Y-%m-%d} · "
               f"取得時間 {observed:%Y-%m-%d %H:%M:%S}（台北）")
    _render_price_basis(chart_quote, ticker, quote)
    if quote.status is QuoteStatus.LAST_VALID:
        st.warning(f"{error}。顯示最後有效收盤價。")
    elif quote.as_of < now.date():
        st.caption("顯示已取得的最近盤後資料，請以交易日辨識。")
