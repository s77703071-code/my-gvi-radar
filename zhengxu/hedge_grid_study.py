"""Offline, cash-funded hedge research on a common session index."""

from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import pandas as pd

from .asset_state import ledger_number
from .hedge_study import HEDGE_RULE_VERSION, check_hedge_rules, hedge_risk_level


HEDGE_GRID_VERSION = "1"
HEDGE_GRID_MODES = ("fixed", "dynamic", "correlation", "market_beta", "portfolio")
MODE_NAMES = {"fixed":"固定比例", "dynamic":"四級動態", "correlation":"相關性", "market_beta":"市場 Beta",
              "portfolio":"投資組合"}
STRATEGIES = {"buy_hold":"買進持有", "traditional_grid":"傳統固定價位網格", "dual_grid":"智慧型雙策略網格",
              "portfolio_unhedged":"持倉與網格組合（未對沖）",
              **{f"hedge_{mode}":f"{name}對沖網格" for mode,name in MODE_NAMES.items()}}
STATISTICAL_MODES = frozenset(("correlation", "market_beta", "portfolio"))
ZERO = Decimal(0)
MIN_VARIANCE = 1e-16


@dataclass(frozen=True)
class HedgeGridPlan:
    mode: str
    total: Decimal
    reserve: Decimal
    trade_cost_pct: Decimal
    risk_thresholds: tuple
    risk_allocations_pct: tuple
    fixed_fraction_pct: Decimal | None = None
    lookback: int | None = None
    minimum_inverse_correlation: Decimal | None = None
    # None preserves the original reserve-coupled ledger for old snapshots.
    primary_budget: Decimal | None = None


def grid_funding_rules(plan):
    rules = check_hedge_rules(plan.risk_thresholds,plan.risk_allocations_pct,plan.total,plan.reserve,
                             plan.trade_cost_pct,allow_zero_reserve=plan.primary_budget is not None)
    _, _, total, reserve, _ = rules
    primary = total - reserve if plan.primary_budget is None else ledger_number(plan.primary_budget)
    if primary is None or not 0 < primary <= total - reserve:
        raise ValueError("主要策略資金須大於零，且與避險預留合計不得超過共同研究本金。")
    return rules, primary, total - primary - reserve


@dataclass(frozen=True)
class HedgeGridMark:
    session: pd.Timestamp
    decision_as_of: pd.Timestamp | None
    level: int | None
    status: str
    correlation: float | None
    primary_beta: float | None
    hedge_beta: float | None
    primary_equity: Decimal
    primary_exposure: Decimal
    hedge_market_value: Decimal
    hedge_cash: Decimal
    hedge_market_pnl: Decimal
    hedge_distribution_income: Decimal
    equity: Decimal
    unhedged_equity: Decimal
    trade_notional: Decimal
    cost: Decimal
    hedge_close: Decimal
    hedge_shares: Decimal | None = None


@dataclass(frozen=True)
class HedgeGridResult:
    mode: str
    initial_capital: Decimal
    marks: tuple[HedgeGridMark, ...]
    rule_version: str = HEDGE_GRID_VERSION
    risk_version: str = HEDGE_RULE_VERSION


def _validated_prices(series, index, label, *, allow_zero=False):
    if not isinstance(series, pd.Series) or not series.index.equals(index):
        raise ValueError(f"{label}必須具有完整一致的共同交易日期。")
    values = pd.to_numeric(series, errors="coerce").astype(float)
    if not np.isfinite(values).all() or (values.lt(0) if allow_zero else values.le(0)).any():
        raise ValueError(f"{label}含有缺失或無效數值。")
    return values


def portfolio_price_basis(closes, initial_weights, capital, *, distributions=None):
    """Form a fixed-share research basket with any residual allocation held as cash."""
    if not isinstance(closes, pd.DataFrame) or closes.empty or not closes.columns.is_unique:
        raise ValueError("請提供各持倉完整且唯一的共同日線。")
    if not initial_weights or set(initial_weights) != set(closes.columns):
        raise ValueError("持倉的起始配置須逐一對應日線。")
    base = ledger_number(capital)
    weights = {symbol: ledger_number(value) for symbol, value in initial_weights.items()}
    if (base is None or base <= 0 or any(value is None or value <= 0 for value in weights.values())
            or sum(weights.values()) > 1):
        raise ValueError("組合須明確提供有效的起始本金與正數持倉比重，合計不得超過 100%。")
    prices = {key: _validated_prices(closes[key], closes.index, key) for key in weights}
    shares = {key:float(base*weights[key]) / price.iloc[0] for key,price in prices.items()}
    exposure = sum(prices[key] * shares[key] for key in prices)
    cash = float(base * (1 - sum(weights.values())))
    entitled = 0
    if distributions is not None:
        if not isinstance(distributions,pd.DataFrame) or set(distributions.columns) != set(weights):
            raise ValueError("組合成分的現金分配資料不完整。")
        for symbol in prices:
            paid = _validated_prices(distributions[symbol],closes.index,f"{symbol} 現金分配",allow_zero=True).copy()
            paid.iloc[0] = 0
            entitled = entitled + paid.cumsum() * shares[symbol]
    return exposure + cash + entitled, exposure


def _rolling_evidence(primary, hedge, reference, lookback):
    primary_returns = primary.pct_change(fill_method=None)
    hedge_returns = hedge.pct_change(fill_method=None)
    primary_window = primary_returns.rolling(lookback)
    hedge_window = hedge_returns.rolling(lookback)
    measurable = primary_window.var().gt(MIN_VARIANCE) & hedge_window.var().gt(MIN_VARIANCE)
    correlation = primary_window.corr(hedge_returns).clip(-1, 1).where(measurable)
    evidence = pd.DataFrame({"correlation": correlation}, index=primary.index)
    if reference is not None:
        reference_returns = reference.pct_change(fill_method=None)
        variance = reference_returns.rolling(lookback).var().where(lambda values: values.gt(MIN_VARIANCE))
        evidence["primary_beta"] = primary_window.cov(reference_returns) / variance
        evidence["hedge_beta"] = hedge_window.cov(reference_returns) / variance
    return evidence.shift(1)


def _number(row, field):
    value = row.get(field)
    return float(value) if value is not None and np.isfinite(value) else None


def meets_inverse_correlation(correlation, minimum):
    return correlation < 0 and -Decimal(str(correlation)) >= minimum


def _target_fraction(mode, risk_cap, fixed, inverse_minimum, evidence, exposure, sleeve):
    correlation, primary_beta, hedge_beta = evidence
    if mode == "fixed":
        return fixed, "configured"
    if mode == "dynamic":
        return risk_cap, "configured"
    if correlation is None:
        return ZERO, "insufficient_evidence"
    if not meets_inverse_correlation(correlation, inverse_minimum):
        return ZERO, "hedge_unsuitable"
    if mode == "market_beta":
        if primary_beta is None or hedge_beta is None:
            return ZERO, "insufficient_evidence"
        if primary_beta <= 0 or hedge_beta >= 0:
            return ZERO, "hedge_unsuitable"
        hedge_value = exposure * Decimal(str(primary_beta)) / -Decimal(str(hedge_beta))
    else:
        hedge_value = exposure * -Decimal(str(correlation))
    return min(risk_cap, hedge_value / sleeve) if sleeve > 0 else ZERO, "evidence_available"


def study_hedge_grid(plan, primary_equity, primary_exposure, hedge_close, *, evaluation_start, market_close=None,
                     signal_value=None, portfolio_basis=None, hedge_distributions=None, observe_configured_modes=True):
    """Mark existing positions first, then execute the prior session's decision at this close."""
    (thresholds, allocations, total, reserve, rate), primary_budget, idle_cash = grid_funding_rules(plan)
    if plan.mode not in HEDGE_GRID_MODES or not isinstance(primary_equity, pd.Series):
        raise ValueError("請選擇有效的對沖模式並提供主要資產淨值。")
    index = primary_equity.index
    if (not isinstance(index, pd.DatetimeIndex) or index.tz is not None or not index.equals(index.normalize())
            or index.hasnans or not index.is_monotonic_increasing or not index.is_unique):
        raise ValueError("共同交易日必須是依序且唯一的日期。")
    start = pd.Timestamp(evaluation_start)
    if start not in index or len(index[index >= start]) < 21:
        raise ValueError("樣本外期間至少需要 21 筆共同日線。")
    primary = _validated_prices(primary_equity, index, "主要資產淨值")
    exposed = _validated_prices(primary_exposure, index, "主要資產交易曝險", allow_zero=True)
    if (exposed > primary).any():
        raise ValueError("研究曝險不得超過主要資產淨值。")
    hedge = _validated_prices(hedge_close, index, "避險標的收盤價")
    if hedge_distributions is not None:
        hedge_distributions = _validated_prices(hedge_distributions, index, "避險標的分配", allow_zero=True)
    sizing_exposure = primary_exposure
    evidence = pd.DataFrame(index=index)
    fixed = ledger_number(plan.fixed_fraction_pct)
    inverse_minimum = ledger_number(plan.minimum_inverse_correlation)
    if plan.mode == "fixed":
        if fixed is None or not 0 <= fixed <= 100:
            raise ValueError("請設定固定對沖比例，範圍為預留資金的 0% 至 100%。")
        fixed /= 100
    statistical = plan.mode in STATISTICAL_MODES
    observe_only = observe_configured_modes and not statistical and plan.lookback is not None
    if statistical or observe_only:
        if (type(plan.lookback) is not int or not 20 <= plan.lookback <= 252
                or (statistical and (inverse_minimum is None or not 0 <= inverse_minimum <= 1))):
            raise ValueError("請設定 20 至 252 個交易日及介於 0 至 1 的最低反向相關強度。")
        reference = (_validated_prices(market_close, index, "市場指數收盤價")
                     if plan.mode == "market_beta" else None)
        signal = primary if signal_value is None else _validated_prices(signal_value, index, "對沖訊號價格")
        if plan.mode == "portfolio":
            if not isinstance(portfolio_basis, tuple) or len(portfolio_basis) != 2:
                raise ValueError("投資組合對沖須提供共同交易日的組合淨值與曝險。")
            signal = _validated_prices(portfolio_basis[0], index, "組合訊號淨值")
            sizing_exposure = portfolio_basis[1]
            _validated_prices(sizing_exposure, index, "組合訊號曝險", allow_zero=True)
        hedge_signal = total_return_price(hedge, hedge_distributions)
        evidence = _rolling_evidence(signal, hedge_signal, reference, plan.lookback)

    cash, units, market_pnl, income = reserve, ZERO, ZERO, ZERO
    peak, prior_primary, prior_exposure = primary_budget, None, None
    prior_date, prior_close = None, None
    marks = []
    for session in index[index >= start]:
        main = Decimal(str(primary_equity.at[session]))
        exposure = Decimal(str(primary_exposure.at[session]))
        close = Decimal(str(hedge_close.at[session]))
        if prior_close is not None:
            market_pnl += units * (close - prior_close)
            if hedge_distributions is not None:
                income += units * Decimal(str(hedge_distributions.at[session]))
        hedge_value = units * close
        observed = evidence.loc[session]
        coefficients = tuple(_number(observed, field) for field in ("correlation", "primary_beta", "hedge_beta"))
        if observe_only and prior_date is None:
            coefficients = (None, None, None)
        trade, cost, level, status = ZERO, ZERO, None, "waiting_first_close"
        if prior_primary is not None:
            drawdown = (peak - prior_primary) / peak * 100
            level = hedge_risk_level(drawdown, thresholds)
            target, status = _target_fraction(plan.mode, allocations[level], fixed, inverse_minimum,
                                              coefficients, prior_exposure, cash + hedge_value)
            trade = (cash + hedge_value) * target - hedge_value
            if trade > 0:
                trade = min(trade, cash / (1 + rate))
            cost = abs(trade) * rate
            units += trade / close
            cash = max(ZERO, cash - trade - cost)
            hedge_value += trade
        peak = max(peak, main)
        equity = main + cash + hedge_value + income
        unhedged = main + reserve
        if plan.primary_budget is not None:
            equity += idle_cash
            unhedged = main + (total - primary_budget)
        marks.append(HedgeGridMark(session, prior_date, level, status, *coefficients, main, exposure,
                                   hedge_value, cash, market_pnl, income, equity, unhedged, trade, cost, close, units))
        prior_primary = main
        prior_exposure = Decimal(str(sizing_exposure.at[session]))
        prior_date, prior_close = session, close
    return HedgeGridResult(plan.mode, total, tuple(marks))


def total_return_price(close, distributions):
    if distributions is None:
        return close
    growth = (close + distributions) / close.shift(1)
    growth.iloc[0] = 1.0
    return growth.cumprod()
