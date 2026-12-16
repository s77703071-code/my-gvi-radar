"""Cash commitment calculator for a synthetic long-only satellite grid.

This is an order-plan what-if, not a broker quote, order, or prediction. Distances
use unrounded Decimal inputs; commissions round up to cents per planned buy.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING, localcontext


CENT = Decimal("0.01")
HUNDRED = Decimal(100)
ZERO = Decimal(0)


@dataclass(frozen=True)
class PlannedBuy:
    price: Decimal
    shares: int
    notional: Decimal
    buy_commission: Decimal
    gross: Decimal


@dataclass(frozen=True)
class GridCommitment:
    orders: tuple[PlannedBuy, ...]
    total_shares: int
    total_notional: Decimal
    average_price: Decimal | None  # Before buy fees; None if none can be planned.
    total_buy_commission: Decimal
    total_gross: Decimal
    budget_exceeded: bool  # False does not mean orders have executed or fit the portfolio.
    lower_price: Decimal
    lower_loss: Decimal  # Cost minus shares marked at the lower bound; no fees.
    shocked_price: Decimal
    shocked_loss: Decimal  # Cost minus shares marked at shocked price; no fees.
    funded_lower_loss: Decimal  # As above plus estimated buy commission; not exit costs.
    funded_shocked_loss: Decimal
    satellite_budget: Decimal
    initial_pct: Decimal
    budget_overage: Decimal
    unfunded_levels: tuple[Decimal, ...]  # Levels at zero shares, do not incur commission.
    quantity_basis: str  # nominal_floor | supplied


def _decimal(value, label, *, minimum=ZERO, maximum=Decimal("1e15")):
    if isinstance(value, bool):
        raise ValueError(f"{label}必須是有限數值")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{label}必須是有限數值") from None
    if not result.is_finite() or not minimum <= result <= maximum:
        raise ValueError(f"{label}超出允許範圍")
    return result


def plan_grid_commitment(reference_price, levels, satellite_budget, *, initial_pct=50,
                         commission_rate_pct=Decimal("0.1425"), min_commission=20,
                         lower_shock_factor=Decimal("0.7"), planned_shares=None) -> GridCommitment:
    """Split nominal budget into an initial buy and equal budgets for lower buys.

    Every order floors shares independently; unused fractions are not transferred
    to other levels. If supplied, explicit quantities replace that default
    in order: reference, then each descending lower price. Upper prices are
    display/sell levels, never counted as
    purchases. Size against the input budget before commissions to preserve an
    auditable proposed schedule. Reserve all planned gross buys concurrently,
    and flag overruns rather than silently shrinking or funding a plan. The
    initial ratio is informational when explicit quantities are supplied.

    Values are denominated in a single currency; commission is per buy, capped
    below by the user-supplied minimum. Exit commission, taxes, and slippage are
    deliberately not modelled. An adverse market price can be lower than either
    scenario and all filled units can lose value simultaneously.
    """
    with localcontext() as ctx:
        ctx.prec = 42
        ref = _decimal(reference_price, "參考價格", minimum=CENT)
        levels = tuple(_decimal(x, "網格價位", minimum=CENT) for x in levels)
        if not 3 <= len(levels) <= 101 or any(a >= b for a,b in zip(levels,levels[1:])):
            raise ValueError("網格須有 3 至 101 個由小到大排列的不重複價位")
        if ref not in levels[1:-1]:
            raise ValueError("參考價格須為網格內層價位")
        budget = _decimal(satellite_budget, "衛星預算")
        initial_split = _decimal(initial_pct, "首筆比例", maximum=HUNDRED)
        commission_rate = _decimal(commission_rate_pct, "買進手續費率", maximum=HUNDRED) / HUNDRED
        min_fee = _decimal(min_commission, "每筆最低買進手續費")
        shock_factor = _decimal(lower_shock_factor, "下緣壓力價格倍率", maximum=Decimal(1))

        initial_budget = budget * initial_split / HUNDRED
        below = tuple(p for p in reversed(levels) if p < ref)
        # Divide by n*price directly before floor, rather than rounding each
        # target order's (potentially repeating) budget first.
        order_prices = (ref, *below)
        if planned_shares is None:
            quantities = (int(initial_budget // ref), *(
                int((budget-initial_budget) // (len(below)*p)) for p in below
            ))
        else:
            quantities = tuple(planned_shares)
            if (len(quantities) != len(order_prices)
                    or any(type(q) is not int or not 0 <= q <= 10**17 for q in quantities)):
                raise ValueError("指定股數須依參考價、下方各價位填寫非負整數")
        planned = tuple(zip(order_prices, quantities))
        orders = []
        for price, shares in planned:
            if not shares:
                continue
            notional = price * shares
            fee = max(min_fee, notional * commission_rate).quantize(CENT, rounding=ROUND_CEILING)
            orders.append(PlannedBuy(price, shares, notional, fee, notional+fee))
        shares = sum(order.shares for order in orders)
        notional = sum((order.notional for order in orders), ZERO)
        fees = sum((order.buy_commission for order in orders), ZERO)
        gross = notional + fees
        lower = levels[0]
        shocked = lower * shock_factor
        lower_loss = notional - shares * lower
        shocked_loss = notional - shares * shocked
        return GridCommitment(
            orders=tuple(orders), total_shares=shares, total_notional=notional,
            average_price=notional / shares if shares else None,
            total_buy_commission=fees, total_gross=gross, budget_exceeded=gross > budget,
            lower_price=lower, lower_loss=lower_loss, shocked_price=shocked,
            shocked_loss=shocked_loss, funded_lower_loss=lower_loss+fees,
            funded_shocked_loss=shocked_loss+fees, satellite_budget=budget,
            initial_pct=initial_split, budget_overage=max(ZERO, gross-budget),
            unfunded_levels=tuple(p for p, qty in planned if not qty),
            quantity_basis="nominal_floor" if planned_shares is None else "supplied",
        )
