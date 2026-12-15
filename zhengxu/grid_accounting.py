"""Average-cost audit of actual simulated grid fills and open inventory."""

from dataclasses import dataclass
from decimal import Decimal


ZERO = Decimal(0)


@dataclass(frozen=True)
class GridInventoryMark:
    equity: Decimal
    exposure: Decimal
    realized: Decimal
    unrealized: Decimal
    costs: Decimal
    shares: Decimal
    distribution_income: Decimal
    cash: Decimal | None = None


@dataclass(frozen=True)
class GridResearchFill:
    session: object
    signal_session: object
    symbol: str
    sleeve: str
    quantity: Decimal
    price: Decimal
    cost: Decimal


class GridAccounting:
    def __init__(self, capital, *, symbol="", sleeve="main"):
        self.cash = Decimal(str(capital))
        self.shares = self.inventory_cost = self.realized = self.costs = self.distribution_income = ZERO
        self.symbol = symbol
        self.sleeve = sleeve
        self.fills = []

    def accrue_distribution(self, amount_per_share):
        self.distribution_income += self.shares * Decimal(str(amount_per_share))

    def fill(self, shares, price, cost_rate, *, session=None, signal_session=None):
        quantity, price, rate = (Decimal(str(value)) for value in (shares, price, cost_rate))
        # Tolerate rounding in the legacy fractional engine when closing all remaining shares.
        quantity = max(quantity, -self.shares)
        if quantity > 0:
            quantity = min(quantity, max(self.cash, ZERO) / (price * (1 + rate)))
        if not quantity:
            return
        notional = quantity * price
        cost = abs(notional) * rate
        self.cash -= notional + cost
        self.costs += cost
        if quantity > 0:
            self.inventory_cost += notional + cost
        else:
            released = self.inventory_cost * (-quantity / self.shares)
            self.realized += -notional - cost - released
            self.inventory_cost -= released
        self.shares += quantity
        if session is not None:
            self.fills.append(GridResearchFill(session,signal_session,self.symbol,self.sleeve,quantity,price,cost))

    def mark(self, price):
        value = self.shares * Decimal(str(price))
        return GridInventoryMark(self.cash + value + self.distribution_income, value, self.realized,
                                 value - self.inventory_cost, self.costs, self.shares, self.distribution_income, self.cash)
