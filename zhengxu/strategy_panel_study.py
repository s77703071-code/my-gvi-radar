"""Compare existing strategy rules across the same historical stock sessions."""

from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
from math import isfinite

import pandas as pd
from yfinance.exceptions import YFException

from .backtest import (
    analyze_indicator_backtest,
    compute_kline_indicator_frame,
    research_strategy_candidates,
    run_strategy_backtest,
)
from .backtest_actions import add_dividend_entitlements, normalize_action_history, read_yahoo_action_history
from .backtest_calendar import TPEX_MARKET, completed_session_dates
from .radar_daily import radar_reference
from .strategy_regimes import BOUNDARY, LOOKBACK, REFERENCE_INDEX, classify_market, read_market_index, summarize_regimes
from .taiwan_holidays import read_twse_closures
from .tpex_market_sessions import check_tpex_daily_sessions, read_tpex_index, read_tpex_month


RULE_VERSION = "multi-symbol-2"
MIN_BARS = 504
MAX_BARS = 1260
INITIAL_CAPITAL = 100000.0
MIN_TRADES = 5


@dataclass(frozen=True)
class StudyCosts:
    fee: float
    sell_tax: float
    slip: float

    def __post_init__(self):
        if any(not isfinite(value) or not 0 <= value <= 5 for value in (self.fee, self.sell_tax, self.slip)):
            raise ValueError("手續費、賣出稅率與滑價各須介於 0% 至 5%。")

    def higher_slippage(self):
        return StudyCosts(self.fee, self.sell_tax, min(2 * self.slip, 5))


def _checked_symbols(symbols):
    if not 2 <= len(symbols) <= 5:
        raise ValueError("請輸入 2 至 5 檔同市場股票。")
    references = [radar_reference(item) for item in symbols]
    names = tuple(symbol for symbol, _, _ in references)
    exchanges = {exchange for _, exchange, _ in references}
    if len(set(names)) != len(names) or len(exchanges) != 1:
        raise ValueError("請使用同市場且互不重複的股票代碼。")
    return names, exchanges.pop()


def _period(history):
    return {"from": history.index[0].date().isoformat(), "through": history.index[-1].date().isoformat(),
            "sessions": len(history)}


def _daily_returns(equity):
    returns = equity.pct_change(fill_method=None)
    returns.iloc[0] = equity.iloc[0] / INITIAL_CAPITAL - 1
    return returns


def _equity_metrics(equity):
    initial = pd.Series([INITIAL_CAPITAL])
    our_series = pd.concat((initial, equity.reset_index(drop=True)), ignore_index=True)
    returns = _daily_returns(equity)
    volatility = returns.std(ddof=1)
    return {
        "return": float(our_series.iloc[-1] / INITIAL_CAPITAL - 1),
        "mdd": float((our_series / our_series.cummax() - 1).min()),
        "sharpe": float((252 ** 0.5) * returns.mean() / volatility) if volatility > 0 else None,
    }


def _study_period(frame, rule, costs, taiwan, *, regimes=None):
    dates = frame.index.strftime("%Y-%m-%d").tolist()
    fills = run_strategy_backtest(frame, rule["entry"], rule["exit"], dates, 3.0, next_open=True)
    first_open = float(frame["Open"].iloc[0])
    analysis = analyze_indicator_backtest(
        frame, fills, INITIAL_CAPITAL, costs.fee, costs.sell_tax, costs.slip, "1日", taiwan,
        benchmark_entry_price=first_open,
    )
    strategy = add_dividend_entitlements(frame, fills, analysis, INITIAL_CAPITAL, costs.fee, costs.slip)
    benchmark = add_dividend_entitlements(frame, fills, analysis, INITIAL_CAPITAL, costs.fee, costs.slip,
                                          benchmark=True, benchmark_entry_price=first_open)
    result = {"trades": analysis["strategy_metrics"]["trade_count"],
              "strategy": _equity_metrics(strategy.equity), "benchmark": _equity_metrics(benchmark.equity)}
    if regimes is not None:
        result["market_regimes"] = summarize_regimes(
            regimes, _daily_returns(strategy.equity), _daily_returns(benchmark.equity),
        )
    return result


def _stats(results):
    returns = [item["strategy"]["return"] for item in results]
    excess = [item["strategy"]["return"] - item["benchmark"]["return"] for item in results]
    benchmark_returns = [item["benchmark"]["return"] for item in results]
    return {
        "average_return": sum(returns) / len(results),
        "average_benchmark": sum(benchmark_returns) / len(results),
        "average_excess": sum(excess) / len(results),
        "deepest_mdd": min(item["strategy"]["mdd"] for item in results),
        "lowest_trade_count": min(item["trades"] for item in results),
    }


def _public_history(symbol, sessions, currency):
    return read_yahoo_action_history(symbol, sessions, currency, equity_only=True)


def run_multi_symbol_study(symbols, start, through, costs, *, read=_public_history, observed_at=None,
                           read_taiwan_closures=read_twse_closures, read_index=read_market_index,
                           read_otc_month=read_tpex_month):
    """Rank on earlier sessions, then evaluate only the selected rule later."""
    names, exchange = _checked_symbols(symbols)
    if through < start or (through - start).days > 1850:
        raise ValueError("請選取最長五年的共同日期範圍。")
    checked_at = observed_at or datetime.now(timezone.utc)
    taiwan = exchange == "XTAI"
    otc_only = all(symbol.endswith(".TWO") for symbol in names)
    read_otc = cache(read_otc_month)
    otc_index = None
    otc_reports = {}
    if otc_only:
        otc_index, reports = read_tpex_index(start,through,observed_at=checked_at,read_month=read_otc)
        otc_reports.update({report.source:report.sha256 for report in reports})
        sessions = otc_index.index
        official_closures, calendar_sources = [], []
    else:
        official_closures, calendar_sources = read_taiwan_closures(start, through) if taiwan else ([], [])
        sessions = completed_session_dates(start, through, exchange, observed_at=checked_at, closed_dates=official_closures)
    if not MIN_BARS <= len(sessions) <= MAX_BARS:
        raise ValueError(f"共同區間須包含 {MIN_BARS} 至 {MAX_BARS} 個已收盤的參照交易日。")
    currency = "TWD" if taiwan else "USD"
    histories, inputs = {}, {}
    for symbol in names:
        try:
            if symbol.endswith(".TWO"):
                proof = check_tpex_daily_sessions(sessions,symbol,start,through,observed_at=checked_at,
                                                 read_month=read_otc)
                otc_reports.update({report.source:report.sha256 for report in proof.reports})
            observed = normalize_action_history(read(symbol, sessions, currency), sessions)
        except ValueError as error:
            raise ValueError(f"{symbol} 的行情或公司事件未通過核對。{error}") from error
        except (ArithmeticError, RuntimeError, TypeError, KeyError, OSError, YFException):
            raise ValueError(f"{symbol} 暫時無法取得可核對的行情與公司事件。") from None
        inputs[symbol] = sha256(
            observed.to_csv(date_format="%Y-%m-%d", float_format="%.17g", lineterminator="\n").encode("utf-8")
        ).hexdigest()
        histories[symbol] = observed

    split = int(len(sessions) * 0.70)
    selection = {name: compute_kline_indicator_frame(frame.iloc[:split], entry_ma_cross_pairs=[(5, 20)])
                 for name, frame in histories.items()}
    tested, winner, best = [], None, None
    for rule in research_strategy_candidates():
        metrics = _stats([_study_period(frame, rule, costs, taiwan) for frame in selection.values()])
        eligible = metrics["lowest_trade_count"] >= MIN_TRADES and metrics["average_excess"] > 0
        tested.append({"strategy": rule["name"], "eligible": eligible, **metrics})
        rank = (metrics["average_excess"], metrics["deepest_mdd"])
        if eligible and (best is None or rank > best):
            winner, best = rule, rank

    validation = []
    stress_cost = costs.higher_slippage()
    index_symbol = "櫃買指數" if otc_only else REFERENCE_INDEX[exchange]
    market = {"status": "not_selected", "index": index_symbol, "lookback": LOOKBACK, "boundary": BOUNDARY}
    if winner is not None:
        try:
            index = otc_index if otc_only else read_index(index_symbol, sessions, currency)
            index_prices, labels = classify_market(index,sessions)
        except (ArithmeticError, RuntimeError, TypeError, KeyError, OSError, ValueError, YFException):
            market["status"], regimes = "unavailable", None
        else:
            index_values = index_prices.to_csv(date_format="%Y-%m-%d", float_format="%.17g", lineterminator="\n")
            market.update(status="available", digest=sha256(index_values.encode("utf-8")).hexdigest())
            regimes = labels.iloc[split:]
        for symbol, history in histories.items():
            # Reuse earlier data for indicator warm-up. Trading and cash start in the holdout.
            frame = compute_kline_indicator_frame(history, entry_ma_cross_pairs=[(5, 20)]).iloc[split:]
            validation.append({
                "symbol": symbol,
                "normal": _study_period(frame, winner, costs, taiwan, regimes=regimes),
                "higher_slippage": _study_period(frame, winner, stress_cost, taiwan) if stress_cost != costs else None,
            })
    result = {
        "version": RULE_VERSION, "currency": currency, "calendar": TPEX_MARKET if otc_only else exchange,
        "calendar_sources": [*calendar_sources,*otc_reports], "announced_closures": [day.isoformat() for day in official_closures],
        "checked_through": pd.Timestamp(checked_at).isoformat(),
        "symbols": names, "input_digests": inputs,
        "costs": {"fee": costs.fee, "sell_tax": costs.sell_tax, "slip": costs.slip, "stress_slip": stress_cost.slip},
        "selection": _period(next(iter(histories.values())).iloc[:split]),
        "holdout": _period(next(iter(histories.values())).iloc[split:]),
        "selected": winner["name"] if winner is not None else None,
        "market_regimes": market,
        "rules": winner["conditions"] if winner is not None else None,
        "candidates": tested, "validation": validation,
    }
    if otc_reports:
        result["tpex_calendar"] = {"sole_market":otc_only,"report_digests":otc_reports}
    return result
