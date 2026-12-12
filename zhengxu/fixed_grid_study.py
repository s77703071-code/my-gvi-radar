"""Replay a generator plan against observed fixed price levels."""

from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_FLOOR

import numpy as np

from .asset_state import ledger_number
from .grid import recommend_dynamic_grid
from .grid_accounting import GridAccounting


FIXED_GRID_VERSION = "1"


@dataclass(frozen=True)
class GridPlan:
    symbol: str
    lower: float
    upper: float
    count: int
    capital: float
    stock_pct: float
    mode: int


@dataclass(frozen=True)
class FixedGridResult:
    grid_path: tuple
    hold_path: tuple
    grid_cost: Decimal
    hold_cost: Decimal
    transactions: int
    calibration_through: object
    evaluation_start: object
    evaluation_end: object
    plan: GridPlan
    grid_marks: tuple = ()
    hold_marks: tuple = ()
    grid_fills: tuple = ()


def validate_grid_plan(plan):
    low, high, capital, percent = (ledger_number(value) for value in (
        plan.lower,plan.upper,plan.capital,plan.stock_pct
    ))
    if (any(value is None for value in (low,high,capital,percent)) or not 0 < low < high
            or capital <= 0 or not 0 <= percent <= 100 or not 3 <= plan.count <= 50
            or plan.mode not in (1,2,3)):
        raise ValueError("網格價格、格數、初始資金或策略參數無效。")
    return low,high,capital,percent/100


def _whole(value):
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


def replay_fixed_grid(frame, plan, costs, *, calibrate=False, distributions=None):
    if frame is None or frame.empty or "Close" not in frame:
        raise ValueError("沒有可用日線。")
    prices = frame["Close"]
    if not prices.index.is_monotonic_increasing or not prices.index.is_unique or prices.index.hasnans:
        raise ValueError("日線必須由舊到新且日期唯一。")
    rates = tuple(ledger_number(rate) for rate in costs)
    if len(rates) != 3 or any(rate is None or not 0 <= rate <= 5 for rate in rates):
        raise ValueError("手續費、賣出稅及滑價須各介於 0% 至 5%。")
    fee,tax,slippage = (rate/100 for rate in rates)
    buy_cost, sell_cost = fee+slippage,fee+tax+slippage

    calibration_through = None
    if calibrate:
        if len(frame) < 81:
            raise ValueError("樣本外比較至少需要 60 筆校準日線和 21 筆評估日線。")
        calibration = frame.iloc[:60]
        lower,upper,count,_ = recommend_dynamic_grid(calibration["Close"].iloc[-1],calibration)
        plan = replace(plan,lower=lower,upper=upper,count=count)
        calibration_through = calibration.index[-1]
        prices = prices.iloc[60:]
    low,high,capital,percent = validate_grid_plan(plan)
    if len(prices) < 5 or not np.isfinite(prices.to_numpy(dtype=float)).all() or (prices <= 0).any():
        raise ValueError("比較需要至少五筆有效收盤價。")

    levels = tuple(low + (high-low)*index/(plan.count-1) for index in range(plan.count))
    first = Decimal(str(prices.iloc[0]))
    holdings = _whole(capital*percent/(first*(1+buy_cost)))
    initial = holdings*first
    cash = capital-initial*(1+buy_cost)
    fixed_quantity = max(1,holdings//plan.count)
    grid_cost = initial*buy_cost
    benchmark = _whole(capital/(first*(1+buy_cost)))
    hold_cost = benchmark*first*buy_cost
    hold_cash = capital-benchmark*first-hold_cost
    grid_book, hold_book = GridAccounting(capital,symbol=plan.symbol), GridAccounting(capital)
    grid_book.fill(holdings,first,buy_cost,session=prices.index[0])
    hold_book.fill(benchmark, first, buy_cost)
    grid_marks, hold_marks = [], []
    grid_path,hold_path = [capital],[capital]
    pending, trades = 0, int(holdings>0)
    previous = first
    previous_session = None
    for session, value in prices.items():
        price = Decimal(str(value))
        if distributions is not None and grid_marks:
            grid_book.accrue_distribution(distributions.at[session])
            hold_book.accrue_distribution(distributions.at[session])
        if pending:
            if plan.mode == 1:
                target = _whole((cash+holdings*price)*percent/price)
                quantity = target-holdings
            elif plan.mode == 2:
                quantity = pending*fixed_quantity
            else:
                magnitude = _whole(Decimal(holdings)*abs(pending)/plan.count)
                quantity = magnitude if pending>0 else -magnitude
            if quantity>0:
                executed = min(quantity,_whole(cash/(price*(1+buy_cost))))
                grid_cost += executed*price*buy_cost
                cash -= executed*price*(1+buy_cost)
            else:
                executed = max(quantity,-holdings)
                grid_cost += -executed*price*sell_cost
                cash -= executed*price*(1-sell_cost)
            holdings += executed
            grid_book.fill(executed,price,buy_cost if executed > 0 else sell_cost,
                           session=session,signal_session=previous_session)
            trades += int(executed != 0)
        grid_marks.append(grid_book.mark(price))
        hold_marks.append(hold_book.mark(price))
        grid_path.append(cash+holdings*price*(1-sell_cost))
        hold_path.append(hold_cash+benchmark*price*(1-sell_cost))
        pending = sum(previous>level>=price for level in levels) - sum(previous<level<=price for level in levels)
        previous = price
        previous_session = session
    return FixedGridResult(tuple(grid_path),tuple(hold_path),grid_cost,hold_cost,trades,
                           calibration_through,prices.index[0],prices.index[-1],plan,
                           tuple(grid_marks),tuple(hold_marks),tuple(grid_book.fills))


def maximum_decline(path):
    peak = path[0]
    maximum = Decimal(0)
    for value in path:
        peak = max(peak,value)
        maximum = max(maximum,(peak-value)/peak)
    return maximum*100
