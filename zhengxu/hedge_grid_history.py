"""Read complete, matched historical sessions and preserve the evidence identity."""

from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256

import numpy as np
import pandas as pd
from yfinance.exceptions import YFException

from .backtest_actions import (
    ACTION_FIELDS, OHLCV, _listed_days, _read_yahoo_actions, align_action_dates, normalize_action_history,
    normalize_price_only_history,
)
from .backtest_calendar import completed_session_dates
from .hedge_grid_tpex import reconcile_tpex_price_gaps
from .hedge_grid_twse import reconcile_twse_price_gaps
from .radar_daily import radar_reference
from .strategy_regimes import REFERENCE_INDEX, read_market_index
from .taiwan_holidays import VERIFIED_EMERGENCY_CLOSURES, read_twse_closures
from .tpex_market_sessions import check_tpex_daily_sessions, read_tpex_month


HISTORY_SOURCE = "Yahoo Finance 歷史日線與現金分配"
PRICE_ONLY_SOURCE = "Yahoo Finance 歷史日線（不計公司事件）"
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
    price_only: bool = False

    @property
    def source(self):
        return PRICE_ONLY_SOURCE if self.price_only else HISTORY_SOURCE


def _digest(frame):
    data = frame.to_csv(date_format="%Y-%m-%d", float_format="%.17g", lineterminator="\n")
    return sha256(data.encode("utf-8")).hexdigest()


def _read_asset(symbol, sessions, currency):
    return _read_yahoo_actions(symbol, sessions, currency, instrument_types=("EQUITY","ETF"))


def _remove_closed_session_carries(frame, closed_dates):
    """Discard a vendor's flat zero-activity placeholder on a verified closure.

    Positive volume, changed prices, unknown events, duplicates, and ordinary
    trading gaps remain invalid; never carry a price forward in the study.
    """
    if (not closed_dates or not isinstance(frame,pd.DataFrame)
            or not isinstance(frame.index,pd.DatetimeIndex) or not frame.index.is_monotonic_increasing
            or not frame.columns.is_unique
            or not set((*OHLCV,*ACTION_FIELDS)).issubset(frame.columns)):
        return frame
    days = frame.index.tz_localize(None).normalize()
    if not days.is_unique:
        return frame
    on_closure = days.date
    fields = list(OHLCV[:4])
    quotes = frame[fields].apply(pd.to_numeric,errors="coerce")
    previous = quotes["Close"].shift()
    zero_events = frame[[*ACTION_FIELDS, *(["Capital Gains"] if "Capital Gains" in frame else [])]].eq(0).all(axis=1)
    carried = quotes.eq(previous,axis=0).all(axis=1) & previous.gt(0)
    if "Adj Close" in frame:
        adjusted = frame["Adj Close"]
        carried &= adjusted.isna() | adjusted.eq(adjusted.shift())
    placeholder = np.isin(on_closure,tuple(closed_dates)) & frame["Volume"].eq(0) & carried & zero_events
    return frame.loc[~placeholder]


def _normalize_asset(symbol, raw, sessions, repair_twse, repair_tpex):
    try:
        return normalize_action_history(raw,sessions), ()
    except ValueError:
        repair = repair_twse if symbol.endswith(".TW") else repair_tpex if symbol.endswith(".TWO") else None
        if (repair is None or not isinstance(raw,pd.DataFrame)
                or "Close" not in raw or not raw["Close"].isna().any()):
            raise
        return repair(symbol,align_action_dates(raw,sessions),sessions)


def read_hedge_grid_history(primary, hedge, start, end, *, portfolio_symbols=(), observed_at=None,
                            read_assets=_read_asset, read_index=read_market_index,
                            read_closures=read_twse_closures, read_sessions=completed_session_dates,
                            repair_twse=reconcile_twse_price_gaps, read_otc_month=read_tpex_month,
                            repair_tpex=reconcile_tpex_price_gaps, price_only=False):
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
    verified_closed = set(closures).intersection(VERIFIED_EMERGENCY_CLOSURES).difference(sessions.date)
    if len(sessions) < 81:
        raise ValueError("研究期間至少需要 81 個已收盤的共同交易日。")
    histories = {}
    exchange_prices = {}
    otc_reports = cache(read_otc_month)
    source_urls = dict.fromkeys(sources)
    otc_fingerprints = {}
    roles = {primary:["主要標的"], hedge:["避險標的"]}
    for symbol, _ in names[2:]:
        if "投資組合成分" not in roles.setdefault(symbol, []):
            roles[symbol].append("投資組合成分")
    for symbol, role_names in roles.items():
        label = f"{'／'.join(role_names)} {symbol}"
        try:
            raw = _remove_closed_session_carries(read_assets(symbol, sessions, currency),verified_closed)
            if price_only:
                history, repaired = normalize_price_only_history(raw,sessions), ()
            else:
                history, repaired = _normalize_asset(symbol,raw,sessions,repair_twse,repair_tpex)
            if symbol.endswith(".TWO"):
                checked = check_tpex_daily_sessions(history.index,symbol,start,end,observed_at=observed,
                                                   read_month=otc_reports)
                source_urls.update(dict.fromkeys(report.source for report in checked.reports))
                otc_fingerprints.update({report.source:report.sha256 for report in checked.reports})
        except ValueError as error:
            raise HedgeGridHistoryUnavailable(f"{label} 的交易日或公司事件尚未通過核對。{error}") from error
        except (ArithmeticError, RuntimeError, TypeError, KeyError, OSError, YFException):
            raise HedgeGridHistoryUnavailable(f"{label} 暫時無法取得可核對的歷史日線。") from None
        if not price_only:
            splits = history.index[history["Stock Splits"].ne(0)]
            if len(splits):
                raise HedgeGridHistoryUnavailable(
                    f"{label} 含拆股或其他股數變動：{_listed_days(splits)}。這段資料待核對後才能比較。"
                )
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
        if market.index.is_unique and not market.index.hasnans:
            placeholder = np.isin(market.index.date,tuple(verified_closed)) & market.isna() & close.isna().to_numpy()
            market = market.loc[~placeholder]
        if not market.index.equals(sessions) or not np.isfinite(market).all() or market.le(0).any():
            missing = sessions.difference(market.index)
            extra = market.index.difference(sessions)
            bad = market.index[~np.isfinite(market) | market.le(0)]
            detail = "；".join(label + _listed_days(days) for label,days in (
                ("缺少：",missing), ("額外：",extra), ("無效收盤價：",bad.dropna()),) if len(days))
            raise ValueError("市場基準缺少相同的共同交易日或有效收盤價。" + detail)
    except ValueError as error:
        raise HedgeGridHistoryUnavailable(f"{index_symbol} 市場基準未通過核對。{error}") from error
    except (ArithmeticError, RuntimeError, TypeError, KeyError, OSError, YFException) as error:
        raise HedgeGridHistoryUnavailable("市場基準的觀察日期或收盤資料暫時無法核對。") from error

    fingerprints = {symbol:_digest(data) for symbol,data in histories.items()}
    fingerprints[index_symbol] = _digest(market.rename("Close"))
    fingerprints.update(otc_fingerprints)
    return HedgeGridHistory(primary, hedge, currency, exchange, tuple(source_urls), observed.isoformat(), index_symbol,
                            market, histories, fingerprints, exchange_prices, price_only)
