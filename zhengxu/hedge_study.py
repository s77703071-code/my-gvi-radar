"""Four-level hedge research using prior-close signals and isolated capital."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

from .asset_state import ledger_number
from .grid import DUAL_GRID_EQUITY, DUAL_GRID_HOLD, _dual_grid_backtest


HEDGE_RULE_VERSION = "1"


@dataclass(frozen=True)
class HedgePath:
    equity: tuple[Decimal, ...]
    levels: tuple[int, ...]
    costs: Decimal
    turnover: Decimal

    @property
    def drawdown(self):
        peak = self.equity[0]
        worst = Decimal(0)
        for value in self.equity:
            peak = max(peak,value)
            worst = max(worst,(peak-value)/peak)
        return worst * 100


def check_hedge_rules(thresholds, fractions, total, reserve, trade_cost_pct, *, allow_zero_reserve=False):
    triggers = tuple(ledger_number(item) for item in thresholds)
    allocations = tuple(ledger_number(item) for item in fractions)
    capital, budget, cost = (ledger_number(item) for item in (total,reserve,trade_cost_pct))
    if (len(triggers) != 3 or any(value is None for value in triggers)
            or not 0 < triggers[0] < triggers[1] < triggers[2] < 100):
        raise ValueError("三個回撤門檻須大於零、依序遞增，且低於 100%。")
    if (len(allocations) != 4 or any(value is None for value in allocations)
            or not 0 <= allocations[0] <= allocations[1] <= allocations[2] <= allocations[3] <= 100):
        raise ValueError("四級避險比例須為預留資金的 0% 至 100%，並依序遞增。")
    if (capital is None or budget is None or not 0 <= budget < capital
            or (budget == 0 and not allow_zero_reserve)):
        raise ValueError("預留避險資金不得為負且須低於共同研究本金。" if allow_zero_reserve
                         else "預留避險資金須大於零，且低於共同研究本金。")
    if cost is None or not 0 <= cost < 100:
        raise ValueError("避險交易成本需介於 0% 至未滿 100%。")
    return triggers,tuple(value/100 for value in allocations),capital,budget,cost/100


def study_hedge(primary_returns, hedge_returns, thresholds, fractions, total, reserve, trade_cost_pct):
    rules = check_hedge_rules(thresholds,fractions,total,reserve,trade_cost_pct)
    _, _, capital, budget, _ = rules
    if len(primary_returns) != len(hedge_returns) or len(primary_returns) < 20:
        raise ValueError("兩組價格至少須有 20 個連續且起訖日期相同的區間。")
    stock = capital - budget
    values = []
    for stock_ret in primary_returns:
        if not isfinite(stock_ret) or stock_ret <= -1:
            raise ValueError("價格變動資料不完整。")
        stock *= 1 + Decimal(str(stock_ret))
        values.append(stock)
    return _overlay_hedge(values,hedge_returns,rules)


def hedge_risk_level(drawdown, thresholds):
    return sum(drawdown >= threshold for threshold in thresholds)


def _overlay_hedge(values, hedge_returns, rules):
    triggers, allocations, capital, budget, rate = rules
    peak = capital - budget
    hedge, cash = Decimal(0), budget
    baseline, equity, levels = [capital], [capital], []
    spent, turnover, previous_drawdown, known_drawdown = (Decimal(0),)*4
    for stock, hedge_ret in zip(values,hedge_returns,strict=True):
        if not isfinite(hedge_ret) or hedge_ret <= -1 or not isfinite(stock) or stock <= 0:
            raise ValueError("價格變動資料不完整。")
        level = hedge_risk_level(known_drawdown, triggers)
        if not levels or level != levels[-1]:
            target = (cash + hedge) * allocations[level]
            trade = target - hedge
            if trade > 0:
                trade = min(trade,cash/(1+rate))
            cost = abs(trade)*rate
            hedge += trade
            cash -= trade + cost
            spent += cost
            turnover += abs(trade)
        hedge *= 1 + Decimal(str(hedge_ret))
        peak = max(peak,stock)
        known_drawdown, previous_drawdown = previous_drawdown, (peak-stock)/peak*100
        baseline.append(stock + budget)
        equity.append(stock + hedge + cash)
        levels.append(level)
    return HedgePath(tuple(baseline),(),Decimal(0),Decimal(0)), HedgePath(tuple(equity),tuple(levels),spent,turnover)


def study_grid_hedge(prices, hedge_returns, *, hedge_inputs, grid_inputs):
    rules = check_hedge_rules(*hedge_inputs)
    _, _, capital, budget, _ = rules
    if not prices.index.equals(hedge_returns.index) or len(prices) < 81:
        raise ValueError("聯合回測至少需要 60 筆校準及 21 筆評估的共同日線。")
    rates = tuple(ledger_number(value) for value in grid_inputs[:3])
    levels = grid_inputs[3]
    if any(rate is None or not 0 <= rate <= 5 for rate in rates) or type(levels) is not int or not 3 <= levels <= 50:
        raise ValueError("請確認網格手續費、稅費、滑價與格數。")
    result = _dual_grid_backtest(prices,float(capital-budget),*(float(rate/100) for rate in rates),grid_levels=levels)
    if result is None:
        raise ValueError("網格資料未通過驗證。")
    _, curves, evidence = result
    evaluation = hedge_returns.reindex(curves["日期"]).copy()
    if evaluation.isna().any():
        raise ValueError("避險與網格的評估日期未完全對齊。")
    evaluation.iloc[0] = 0.0
    grid = tuple(Decimal(str(value)) for value in curves[DUAL_GRID_EQUITY])
    hold = tuple(Decimal(str(value)) for value in curves[DUAL_GRID_HOLD])
    plain_grid, hedged_grid = _overlay_hedge(grid,evaluation,rules)
    plain_hold, hedged_hold = _overlay_hedge(hold,evaluation,rules)
    return (plain_hold,hedged_hold,plain_grid,hedged_grid),evidence
