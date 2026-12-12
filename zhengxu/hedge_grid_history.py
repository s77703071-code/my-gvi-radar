"""Read complete, matched historical sessions and preserve the evidence identity."""

from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256

import numpy as np
import pandas as pd
from yfinance.exceptions import YFException

from .backtest_actions import _read_yahoo_actions, normalize_action_history
from .backtest_calendar import completed_session_dates
from .hedge_grid_tpex import reconcile_tpex_price_gaps
from .hedge_grid_twse import reconcile_twse_price_gaps
from .radar_daily import radar_reference
from .strategy_regimes import REFERENCE_INDEX, read_market_index
from .taiwan_holidays import read_twse_closures
from .tpex_market_sessions import check_tpex_daily_sessions, read_tpex_month


HISTORY_SOURCE = "Yahoo Finance 歷史日線與現金分配"
EXCHANGE_PRICE_SOURCES = {
    "TW": "證交所個股日成交資訊",
    "TWO": "櫃買中心上櫃股票行情",
}


def grid_price_source(symbol, session, verified_exchange_gaps):
    if session.date().isoformat() not in verified_exchange_gaps.get(symbol, ()):
        return "Yahoo Finance"
    return EXCHANGE_PRICE_SOURCES.get(symbol.rsplit(".", 1)[-1], "交易所來源待核對")


class HedgeGridHistoryUnavailable(ValueError):
    """A historical source failed to return verifiable data for a valid request."""


@dataclass(frozen=True)
class HedgeGridHistory:
    primary: str
    hedge: str
    currency: str
    exchange_reference: str
    calendar_sources: tuple[str, ...]
    observed_at: str
    market_symbol: str
    market: pd.Series
    histories: dict[str, pd.DataFrame]
    digests: dict[str, str]
    exchange_price_days: dict[str, tuple[str, ...]]


def _digest(frame):
    data = frame.to_csv(date_format="%Y-%m-%d", float_format="%.17g", lineterminator="\n")
    return sha256(data.encode("utf-8")).hexdigest()


def _read_asset(symbol, sessions, currency):
    return _read_yahoo_actions(symbol, sessions, currency, instrument_types=("EQUITY","ETF"))


def _normalize_asset(symbol, raw, sessions, repair_twse, repair_tpex):
    try:
        return normalize_action_history(raw,sessions), ()
    except ValueError:
        repair = repair_twse if symbol.endswith(".TW") else repair_tpex if symbol.endswith(".TWO") else None
        if (repair is None or not isinstance(raw,pd.DataFrame)
                or "Close" not in raw or not raw["Close"].isna().any()):
            raise
        return repair(symbol,raw,sessions)


def read_hedge_grid_history(primary, hedge, start, end, *, portfolio_symbols=(), observed_at=None,
                            read_assets=_read_asset, read_index=read_market_index,
                            read_closures=read_twse_closures, read_sessions=completed_session_dates,
                            repair_twse=reconcile_twse_price_gaps, read_otc_month=read_tpex_month,
                            repair_tpex=reconcile_tpex_price_gaps):
    if end < start or (end - start).days > 1850:
        raise ValueError("請輸入最多五年的有效研究期間。")
    names = tuple(radar_reference(symbol)[:2] for symbol in (primary, hedge, *portfolio_symbols))
    if (names[0][0] == names[1][0] or len(portfolio_symbols) > 8
            or len({exchange for _,exchange in names}) != 1):
        raise ValueError("主要標的、避險標的與最多八檔組合成分須為同一參照市場，且主要和避險標的須不同。")
    primary, hedge = (name for name,_ in names[:2])
    exchange = names[0][1]
    currency = "TWD" if exchange == "XTAI" else "USD"
    observed = pd.Timestamp(observed_at or datetime.now(timezone.utc))
    try:
        closures, sources = read_closures(start, end) if exchange == "XTAI" else ((), ())
    except (OSError, RuntimeError, ValueError):
        raise HedgeGridHistoryUnavailable("市場交易日資料暫時無法核對。") from None
    sessions = read_sessions(start, end, exchange, observed_at=observed, closed_dates=closures)
    if len(sessions) < 81:
        raise ValueError("研究期間至少需要 81 個已收盤的共同交易日。")
    histories = {}
    exchange_prices = {}
    otc_reports = cache(read_otc_month)
    source_urls = dict.fromkeys(sources)
    otc_fingerprints = {}
    for symbol in dict.fromkeys(name for name,_ in names):
        try:
            raw = read_assets(symbol, sessions, currency)
            history, repaired = _normalize_asset(symbol,raw,sessions,repair_twse,repair_tpex)
            if symbol.endswith(".TWO"):
                checked = check_tpex_daily_sessions(history.index,symbol,start,end,observed_at=observed,
                                                   read_month=otc_reports)
                source_urls.update(dict.fromkeys(report.source for report in checked.reports))
                otc_fingerprints.update({report.source:report.sha256 for report in checked.reports})
        except ValueError as error:
            raise HedgeGridHistoryUnavailable(f"{symbol} 的交易日或公司事件尚未通過核對。{error}") from error
        except (ArithmeticError, RuntimeError, TypeError, KeyError, OSError, YFException):
            raise HedgeGridHistoryUnavailable(f"{symbol} 暫時無法取得可核對的歷史日線。") from None
        if history["Stock Splits"].ne(0).any():
            raise ValueError(f"{symbol} 含拆股或其他股數變動，這段資料待核對後才能比較。")
        histories[symbol] = history
        if repaired:
            exchange_prices[symbol] = repaired

    index_symbol = REFERENCE_INDEX[exchange]
    try:
        close = read_index(index_symbol, sessions, currency)
        if not isinstance(close, pd.Series) or not isinstance(close.index, pd.DatetimeIndex):
            raise ValueError("市場基準缺少交易日索引。")
        market = pd.to_numeric(close, errors="coerce").copy()
        market.index = market.index.tz_localize(None).normalize()
        if not market.index.equals(sessions) or not np.isfinite(market).all() or market.le(0).any():
            raise ValueError("市場基準缺少相同的共同交易日或有效收盤價。")
    except (ArithmeticError, RuntimeError, TypeError, KeyError, OSError, ValueError, YFException) as error:
        raise HedgeGridHistoryUnavailable("市場基準的觀察日期或收盤資料暫時無法核對。") from error

    fingerprints = {symbol:_digest(data) for symbol,data in histories.items()}
    fingerprints[index_symbol] = _digest(market.rename("Close"))
    fingerprints.update(otc_fingerprints)
    return HedgeGridHistory(primary, hedge, currency, exchange, tuple(source_urls), observed.isoformat(), index_symbol,
                            market, histories, fingerprints, exchange_prices)
