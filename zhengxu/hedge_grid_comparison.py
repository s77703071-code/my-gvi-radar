"""Compare grid and hedge paths on an identical out-of-sample history."""

from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_FLOOR

import numpy as np
import pandas as pd

from .asset_state import ledger_number
from .fixed_grid_study import GridPlan, replay_fixed_grid
from .grid import _dual_grid_backtest
from .grid_accounting import GridAccounting, GridInventoryMark, GridResearchFill, ZERO
from .grid_market_regime import MARKET_REGIMES
from .hedge_grid_study import _validated_prices, grid_funding_rules, portfolio_price_basis, study_hedge_grid, total_return_price


GRID_COMPARISON_VERSION = "3"
CALIBRATION_SESSIONS = 60
HEDGE_RISK_HISTORY_VERSION = "1"
HISTORICAL_STRESS_VERSION = "1"
RISK_WINDOW = 20


@dataclass(frozen=True)
class GridComparisonPath:
    strategy: str
    equity: tuple
    invested: tuple
    realized: Decimal
    unrealized: Decimal
    hedge_pnl: Decimal
    distribution_income: Decimal
    costs: Decimal
    hedge_marks: tuple = ()
    fills: tuple[GridResearchFill, ...] = ()
    ending_basket_exposure: Decimal = ZERO
    ending_basket_hedge_exposure: Decimal = ZERO
    ending_cash: Decimal | None = None
    ending_main_shares: Decimal | None = None
    ending_hedge_shares: Decimal | None = None
    ending_basket_shares: tuple[tuple[str, Decimal], ...] = ()


@dataclass(frozen=True)
class GridComparison:
    initial_capital: Decimal
    calibration_start: pd.Timestamp
    calibration_end: pd.Timestamp
    sessions: pd.DatetimeIndex
    paths: tuple[GridComparisonPath, ...]
    traditional_plan: GridPlan
    dual_levels: tuple[float, float, int]
    version: str = GRID_COMPARISON_VERSION
    primary_budget: Decimal | None = None
    hedge_budget: Decimal | None = None


@dataclass(frozen=True)
class GridStressScenario:
    name: str
    primary_change_pct: Decimal
    hedge_change_pct: Decimal
    basket_change_pct: Decimal | None = None


@dataclass(frozen=True)
class GridPortfolioAllocation:
    grid_share_pct: Decimal
    weights: dict
    histories: dict[str, pd.DataFrame]


def _marks_path(strategy, marks, reserve=ZERO, hedge_marks=(), *, fills=(), hedge_symbol="",
                basket_exposures=(ZERO, ZERO), basket_shares=()):
    if hedge_marks:
        equity = tuple(mark.equity for mark in hedge_marks)
        invested = tuple(main.exposure + overlay.hedge_market_value
                         for main, overlay in zip(marks, hedge_marks, strict=True))
        hedge_cost = sum(mark.cost for mark in hedge_marks)
        hedge_pnl = hedge_marks[-1].hedge_market_pnl - hedge_cost
        hedge_fills = tuple(GridResearchFill(
            mark.session,mark.decision_as_of,hedge_symbol,"hedge",mark.trade_notional / mark.hedge_close,
            mark.hedge_close,mark.cost,
        ) for mark in hedge_marks if mark.trade_notional != 0)
        fills = (*fills,*hedge_fills)
    else:
        equity = tuple(mark.equity + reserve for mark in marks)
        invested = tuple(mark.exposure for mark in marks)
        hedge_pnl = hedge_cost = ZERO
    last = marks[-1]
    income = last.distribution_income + (hedge_marks[-1].hedge_distribution_income if hedge_marks else ZERO)
    overlay = hedge_marks[-1] if hedge_marks else None
    terminal_cash = None if last.cash is None else last.cash + reserve + (overlay.hedge_cash if overlay else ZERO)
    terminal_hedge_shares = overlay.hedge_shares if overlay else ZERO
    return GridComparisonPath(strategy, equity, invested, last.realized, last.unrealized,
                              hedge_pnl, income, last.costs + hedge_cost, hedge_marks,
                              tuple(sorted(fills,key=lambda item:item.session)), *basket_exposures,
                              terminal_cash,last.shares,terminal_hedge_shares,basket_shares)


def _buy_hold_marks(prices, distributions, initial, cost, symbol, *, sleeve="main"):
    book = GridAccounting(initial,symbol=symbol,sleeve=sleeve)
    first = Decimal(str(prices.iloc[0]))
    whole = (initial / (first * (1 + cost))).to_integral_value(rounding=ROUND_FLOOR)
    book.fill(whole,first,cost,session=prices.index[0])
    marks = []
    for day,value in prices.items():
        if distributions is not None and marks:
            book.accrue_distribution(distributions.at[day])
        marks.append(book.mark(value))
    return tuple(marks),tuple(book.fills)


def _valued_marks(marks, dates, sessions, initial):
    equity = pd.Series(initial,index=dates,dtype=object)
    exposure = pd.Series(ZERO,index=dates,dtype=object)
    equity.loc[sessions] = [mark.equity for mark in marks]
    exposure.loc[sessions] = [mark.exposure for mark in marks]
    return equity, exposure


def _portfolio_marks(allocation, close, distributions, sessions, capital, rates, grid_plan, hedge_symbol):
    fraction = ledger_number(allocation.grid_share_pct)
    if (fraction is None or not 0 < fraction < 100 or not allocation.weights
            or set(allocation.weights) != set(allocation.histories)):
        raise ValueError("請設定組合中網格出資比例及其餘歷史持倉配置。")
    fee,tax,slip = rates
    grid_capital = capital * fraction / 100
    passive_capital = capital - grid_capital
    prices, payments = {}, {}
    for symbol,bars in allocation.histories.items():
        if "Stock Splits" in bars and not bars["Stock Splits"].eq(0).all():
            raise ValueError(f"{symbol} 含尚未核對的股數變動。")
        prices[symbol] = _validated_prices(bars["Close"],close.index,f"{symbol} 收盤價")
        payments[symbol] = _validated_prices(bars["Dividends"],close.index,f"{symbol} 現金分配",allow_zero=True)
    portfolio_signal,_ = portfolio_price_basis(pd.DataFrame(prices),allocation.weights,passive_capital,
                                                 distributions=pd.DataFrame(payments))
    grid_signal = total_return_price(close,distributions)
    signal = portfolio_signal + grid_signal / grid_signal.iloc[0] * float(grid_capital)
    grid_result = _dual_grid_backtest(close,float(grid_capital),float(fee),float(tax),float(slip),grid_plan.count,
                                     next_close=True,distributions=distributions,symbol=grid_plan.symbol)
    marks_by_holding = [grid_result[2]["grid_marks"]]
    fills = list(grid_result[2]["grid_fills"])
    closing_holdings = {}
    closing_shares = {}
    remainder = passive_capital
    for symbol,weight in allocation.weights.items():
        budget = passive_capital * Decimal(str(weight))
        remainder -= budget
        marks, holding_fills = _buy_hold_marks(prices[symbol].loc[sessions],payments[symbol],budget,fee+slip,
                                              symbol,sleeve="basket")
        marks_by_holding.append(marks)
        closing_holdings[symbol] = marks[-1].exposure
        closing_shares[symbol] = marks[-1].shares
        fills.extend(holding_fills)
    marks = tuple(GridInventoryMark(
        sum(mark.equity for mark in group) + remainder, sum(mark.exposure for mark in group),
        sum(mark.realized for mark in group), sum(mark.unrealized for mark in group),
        sum(mark.costs for mark in group), group[0].shares, sum(mark.distribution_income for mark in group),
        (sum(mark.cash for mark in group) + remainder if all(mark.cash is not None for mark in group) else None),
    ) for group in zip(*marks_by_holding,strict=True))
    other_exposure = sum((value for symbol,value in closing_holdings.items()
                          if symbol not in (grid_plan.symbol, hedge_symbol)), ZERO)
    return (marks,signal,tuple(fills),(other_exposure, closing_holdings.get(hedge_symbol, ZERO)),
            tuple(closing_shares.items()))


def compare_hedge_grid(frame, hedge_close, grid_plan, hedge_plan, costs, *, extra_mode=None,
                       market_close=None, portfolio_allocation=None, hedge_distributions=None,
                       hedge_symbol="避險標的", observe_configured_modes=True):
    if not isinstance(frame, pd.DataFrame) or "Close" not in frame:
        raise ValueError("策略比較需要共同日線。")
    dates = frame.index
    if (not isinstance(dates, pd.DatetimeIndex) or dates.tz is not None or not dates.equals(dates.normalize())
            or dates.hasnans or not dates.is_unique or not dates.is_monotonic_increasing
            or len(dates) < CALIBRATION_SESSIONS + 21):
        raise ValueError("須提供按順序排列的 60 筆校準日線及至少 21 筆樣本外日線。")
    close = _validated_prices(frame["Close"], dates, "主要標的收盤價")
    if "Stock Splits" in frame and not frame["Stock Splits"].eq(0).all():
        raise ValueError("主要標的含股數調整或未核對的公司事件，暫停比較。")
    distributions = (_validated_prices(frame["Dividends"], dates, "主要標的分配", allow_zero=True)
                     if "Dividends" in frame else None)
    hedge_close = _validated_prices(hedge_close, dates, "避險標的收盤價")
    (_, _, capital, reserve, _), primary_capital, idle_cash = grid_funding_rules(hedge_plan)
    independent = hedge_plan.primary_budget is not None
    reserved_cash = capital - primary_capital if independent else reserve
    rates = tuple(ledger_number(rate) for rate in costs)
    if len(rates) != 3 or any(rate is None or not 0 <= rate <= 5 for rate in rates):
        raise ValueError("手續費、賣出稅及滑價須各介於 0% 至 5%。")
    fee, tax, slip = (rate / 100 for rate in rates)
    sessions = dates[CALIBRATION_SESSIONS:]
    fixed = replay_fixed_grid(frame, replace(grid_plan, capital=primary_capital), rates,
                             calibrate=True, distributions=distributions)
    dual_result = _dual_grid_backtest(close, float(primary_capital), float(fee), float(tax), float(slip),
                                     grid_levels=grid_plan.count, next_close=True, distributions=distributions,
                                     symbol=grid_plan.symbol)
    if dual_result is None:
        raise ValueError("資料未通過雙策略回測檢查。")
    _, dual_curve, dual_evidence = dual_result
    dual_marks = dual_evidence["grid_marks"]
    dual_fills = dual_evidence["grid_fills"]
    if not pd.DatetimeIndex(dual_curve["日期"]).equals(sessions) or len(fixed.grid_marks) != len(sessions):
        raise ValueError("各組策略的樣本外日期未完全對齊。")

    hold_marks,hold_fills = _buy_hold_marks(close.loc[sessions],distributions,
                                          primary_capital if independent else capital,fee+slip,grid_plan.symbol)
    paths = [_marks_path("buy_hold",hold_marks,reserved_cash if independent else ZERO,fills=hold_fills),
             _marks_path("traditional_grid",fixed.grid_marks,reserved_cash,fills=fixed.grid_fills),
             _marks_path("dual_grid",dual_marks,reserved_cash,fills=dual_fills)]
    base_equity,base_exposure = _valued_marks(dual_marks,dates,sessions,primary_capital)
    selected = ["fixed", "dynamic"]
    if extra_mode is not None and extra_mode not in (*selected,"portfolio"):
        selected.append(extra_mode)
    for mode in selected:
        overlay = study_hedge_grid(replace(hedge_plan, mode=mode), base_equity, base_exposure, hedge_close,
                                   evaluation_start=sessions[0], signal_value=total_return_price(close, distributions),
                                   market_close=market_close, hedge_distributions=hedge_distributions,
                                   observe_configured_modes=observe_configured_modes)
        paths.append(_marks_path(f"hedge_{mode}",dual_marks,idle_cash,hedge_marks=overlay.marks,fills=dual_fills,
                                 hedge_symbol=hedge_symbol))
    if extra_mode == "portfolio":
        if not isinstance(portfolio_allocation,GridPortfolioAllocation):
            raise ValueError("投資組合模式需要歷史持倉與網格資金配置。")
        marks,signal,fills,basket_exposures,basket_shares = _portfolio_marks(
            portfolio_allocation,close,distributions,sessions,primary_capital,(fee,tax,slip),grid_plan,hedge_symbol,
        )
        equity,exposure = _valued_marks(marks,dates,sessions,primary_capital)
        overlay = study_hedge_grid(replace(hedge_plan,mode="portfolio"),equity,exposure,hedge_close,
                                   evaluation_start=sessions[0],portfolio_basis=(signal,exposure),
                                   hedge_distributions=hedge_distributions)
        paths.extend((_marks_path("portfolio_unhedged",marks,reserved_cash,fills=fills,
                                  basket_exposures=basket_exposures,basket_shares=basket_shares),
                      _marks_path("hedge_portfolio",marks,idle_cash,hedge_marks=overlay.marks,fills=fills,
                                  hedge_symbol=hedge_symbol,basket_exposures=basket_exposures,basket_shares=basket_shares)))
    dual_levels = (dual_evidence["lower"], dual_evidence["upper"], grid_plan.count)
    return GridComparison(capital, dates[0], dates[CALIBRATION_SESSIONS - 1], sessions, tuple(paths),
                          fixed.plan, dual_levels, primary_budget=primary_capital if independent else None,
                          hedge_budget=reserve if independent else None)


def comparison_metrics(result, path, *, legacy_annualization=False):
    equity = np.array((result.initial_capital, *path.equity), dtype=float)
    changes = np.diff(equity) / equity[:-1]
    drawdown = abs(float((equity / np.maximum.accumulate(equity) - 1).min()))
    total = float(equity[-1] / equity[0] - 1)
    opening = result.sessions[0] if legacy_annualization else result.calibration_end
    years = (result.sessions[-1] - opening).days / 365.25
    cagr = sharpe = sortino = calmar = None
    if years >= 0.5 and len(changes) >= 20:
        annual = np.expm1(np.log(equity[-1] / equity[0]) / years)
        deviation = float(changes.std(ddof=1))
        downside = float(np.sqrt(np.mean(np.square(np.minimum(changes, 0)))))
        cagr = float(annual) if np.isfinite(annual) else None
        sharpe = float(changes.mean() / deviation * np.sqrt(252)) if deviation > 0 else None
        sortino = float(changes.mean() / downside * np.sqrt(252)) if downside > 0 else None
        calmar = cagr / drawdown if cagr is not None and drawdown > 0 else None
    return {
        "ending_equity": path.equity[-1], "cumulative_return": total, "annualized_return": cagr,
        "max_drawdown": drawdown, "sharpe": sharpe, "sortino": sortino, "calmar": calmar,
        "capital_utilization": float(np.mean(np.array(path.invested, dtype=float) / equity[1:])),
        "realized_pnl": path.realized, "inventory_pnl": path.unrealized, "hedge_pnl": path.hedge_pnl,
        "transaction_costs": path.costs, "distribution_income": path.distribution_income,
    }


def unhedged_grid_reference(strategy):
    return "portfolio_unhedged" if strategy == "hedge_portfolio" else "dual_grid"


def stress_grid_comparison(result, scenarios):
    """Apply simultaneous hypothetical price shocks to final positions without new fills."""
    rows = []
    for scenario in scenarios:
        primary, hedge = (ledger_number(value) for value in (scenario.primary_change_pct, scenario.hedge_change_pct))
        separate_basket = scenario.basket_change_pct is not None
        basket = ledger_number(scenario.basket_change_pct) if separate_basket else primary
        if (not isinstance(scenario.name, str) or not scenario.name.strip()
                or any(value is None or value < -100 for value in (primary, hedge, basket))):
            raise ValueError("壓力情境須命名，變動幅度不得低於 -100%。")
        for path in result.paths:
            ending = path.equity[-1]
            hedge_value = path.hedge_marks[-1].hedge_market_value if path.hedge_marks else ZERO
            basket_value = path.ending_basket_exposure if separate_basket else ZERO
            if separate_basket:
                hedge_value += path.ending_basket_hedge_exposure
            main_delta = (path.invested[-1] - hedge_value - basket_value) * primary / 100
            basket_delta = basket_value * basket / 100
            hedge_delta = hedge_value * hedge / 100
            shocked = ending + main_delta + hedge_delta
            if separate_basket:
                shocked += basket_delta
            row = {"scenario":scenario.name, "strategy":path.strategy, "equity":shocked,
                   "change":shocked - ending, "change_pct":(shocked - ending) / ending * 100,
                   "primary_change":main_delta, "hedge_change":hedge_delta}
            if separate_basket:
                row["basket_change"] = basket_delta
                row["shocks_pct"] = {"primary":primary, "basket":basket, "hedge":hedge}
            rows.append(row)
    return rows


def historical_grid_stress(result, benchmark, threshold_pct):
    """Measure every qualifying holdout day from the completed benchmark and path closes."""
    threshold = ledger_number(threshold_pct)
    if threshold is None or not 0 < threshold < 100:
        raise ValueError("極端日變動門檻須介於 0% 與 100% 之間。")
    index = result.sessions.insert(0, result.calibration_end)
    if not isinstance(benchmark, pd.Series) or not benchmark.index.is_unique:
        raise ValueError("極端日核對需要依交易日保存的唯一市場收盤。")
    prices = tuple(Decimal(str(price)) for price in _validated_prices(benchmark.reindex(index), index, "市場收盤"))
    equity = {path.strategy: (result.initial_capital, *path.equity) for path in result.paths}
    if any(len(values) != len(index) or any(value <= 0 for value in values) for values in equity.values()):
        raise ValueError("極端日核對缺少完整有效的策略淨值。")

    rows = []
    for end, day in enumerate(result.sessions, start=1):
        prior = prices[end - 1]
        change = (prices[end] - prior) * 100
        if abs(change) < threshold * prior:
            continue
        rows.append({
            "date": day.date().isoformat(),
            "benchmark_pct": change / prior,
            "strategy_pct": {strategy: (values[end] - values[end - 1]) * 100 / values[end - 1]
                             for strategy, values in equity.items()},
        })
    return rows


def historical_hedge_effects(paths, stress_days):
    """Pair each hedge with its own unhedged path on the same extreme market days."""
    directions = {
        "up": [row["strategy_pct"] for row in stress_days if row["benchmark_pct"] > 0],
        "down": [row["strategy_pct"] for row in stress_days if row["benchmark_pct"] < 0],
    }
    effects = {}
    for path in paths:
        if not path.hedge_marks:
            continue
        strategy = path.strategy
        reference = unhedged_grid_reference(strategy)
        effects[strategy] = {}
        for direction, observations in directions.items():
            differentials = [row[strategy] - row[reference] for row in observations]
            effects[strategy][direction] = {
                "outperformed": sum(value > 0 for value in differentials),
                "underperformed": sum(value < 0 for value in differentials),
                "equal": sum(value == 0 for value in differentials),
                "mean_difference_pct_points": sum(differentials, ZERO) / len(differentials) if differentials else None,
            }
    return effects


def hedge_risk_history(result, strategy):
    """Return aligned risk observations using only information through each marked session."""
    selected = next((path for path in result.paths if path.strategy == strategy and path.hedge_marks), None)
    if selected is None:
        raise ValueError("所選策略沒有可核對的對沖資料。")
    if not result.sessions.equals(pd.DatetimeIndex(mark.session for mark in selected.hedge_marks)):
        raise ValueError("對沖風險紀錄缺少對應的交易日。")
    paired = pd.DataFrame({
        "hedged": [float(mark.equity) for mark in selected.hedge_marks],
        "unhedged": [float(mark.unhedged_equity) for mark in selected.hedge_marks],
    }, index=result.sessions)
    initial = float(result.initial_capital)
    if not np.isfinite(initial) or initial <= 0 or not np.isfinite(paired.to_numpy()).all() or paired.le(0).any().any():
        raise ValueError("無法核對策略淨值或原始本金。")
    peaks = paired.cummax().clip(lower=initial)
    changes = paired.div(paired.shift(1, fill_value=initial)).sub(1)
    drawdowns = paired.div(peaks).sub(1)
    volatility = changes.rolling(RISK_WINDOW).std()
    return pd.DataFrame({
        "hedged_drawdown": drawdowns["hedged"],
        "unhedged_drawdown": drawdowns["unhedged"],
        "hedged_volatility": volatility["hedged"],
        "unhedged_volatility": volatility["unhedged"],
        "nav_difference": paired["hedged"] - paired["unhedged"],
        "hedge_share": np.array([float(mark.hedge_market_value) for mark in selected.hedge_marks]) / paired["hedged"],
        "correlation": [mark.correlation for mark in selected.hedge_marks],
        "decision_as_of": [mark.decision_as_of for mark in selected.hedge_marks],
        "status": [mark.status for mark in selected.hedge_marks],
    }, index=result.sessions)


def historical_grid_regimes(result, evidence):
    """Summarize all classified holdout sessions, including mixed or missing evidence."""
    if not isinstance(evidence, pd.DataFrame) or "regime" not in evidence or not evidence.index.is_unique:
        raise ValueError("無法核對市場環境分類。")
    regimes = evidence["regime"].reindex(result.sessions)
    if not regimes.isin(MARKET_REGIMES).all():
        raise ValueError("市場環境分類缺少完整的樣本外交易日。")
    rows = []
    for path in result.paths:
        equity = np.array((result.initial_capital, *path.equity), dtype=float)
        returns = np.diff(equity) / equity[:-1]
        for regime in MARKET_REGIMES:
            selected = returns[regimes.eq(regime).to_numpy()]
            rows.append({"strategy":path.strategy, "regime":regime, "sessions":len(selected),
                         "mean_return":float(selected.mean()) if len(selected) >= 5 else None,
                         "worst_return":float(selected.min()) if len(selected) else None})
    return rows
