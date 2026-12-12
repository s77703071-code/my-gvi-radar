"""Moving-average realized profit from one account's effective long-only fills."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from .asset_state import ledger_number


METHOD_VERSION = "WAC-1"
STARTING_BALANCE = "期初持倉或買入紀錄不足"
MIXED_DAY = "同日有買有賣，缺少成交順序"
BUY_COST = "買入費用未填"
SELL_COST = "賣出費用未填"


@dataclass(frozen=True)
class Fill:
    operation_id: str
    day: date
    symbol: str
    currency: str
    side: str
    quantity: Decimal
    gross: Decimal
    expenses: Decimal | None


@dataclass(frozen=True)
class RealizedSale:
    fill: Fill
    basis: Decimal | None
    proceeds: Decimal | None
    status: str

    @property
    def realized(self):
        if self.proceeds is None or self.basis is None:
            return None
        with localcontext() as precision:
            precision.prec = 96
            return self.proceeds - self.basis


@dataclass
class Inventory:
    quantity: Decimal | None = Decimal(0)
    basis: Decimal | None = Decimal(0)
    issue: str = ""


def _group_fills(rows, end):
    grouped = defaultdict(list)
    seen = set()
    for row in rows:
        day = date.fromisoformat(row["executed_on"])
        identity, symbol, currency, side = (row[field] for field in ("operation_id","symbol","currency","side"))
        quantity, unit_price = (ledger_number(row[field]) for field in ("quantity","unit_price"))
        fee, tax = (ledger_number(row[name]) for name in ("fee","tax"))
        if (any(not isinstance(value,str) or not value.strip() for value in (identity,symbol,currency))
                or identity in seen or side not in ("buy","sell")
                or quantity is None or quantity<=0 or unit_price is None or unit_price<=0
                or any(row[key] is not None and (value is None or value<0) for key,value in (("fee",fee),("tax",tax)))):
            raise ValueError("成交紀錄有重複識別、缺欄或無效數值。")
        seen.add(identity)
        if end is None or day<=end:
            expense = fee + tax if fee is not None and tax is not None else None
            grouped[day,currency,symbol].append(Fill(identity, day, symbol, currency, side, quantity,
                                                     quantity*unit_price, expense))
    return grouped


def _settle_day(inventory, fills):
    buys = [fill for fill in fills if fill.side=="buy"]
    sales = [fill for fill in fills if fill.side=="sell"]
    bought = sum((fill.quantity for fill in buys),Decimal(0))
    sold = sum((fill.quantity for fill in sales),Decimal(0))
    quantity, basis, issue = inventory.quantity, inventory.basis, inventory.issue
    before_known = quantity is not None and quantity + bought >= sold
    if not before_known:
        inventory.quantity, inventory.basis, inventory.issue = None, None, STARTING_BALANCE
        return [RealizedSale(fill, None, _proceeds(fill), STARTING_BALANCE) for fill in sales]
    remaining = quantity + bought - sold
    inventory.quantity = remaining
    if buys and sales:
        inventory.basis = None if remaining else Decimal(0)
        inventory.issue = MIXED_DAY if remaining else ""
        return [RealizedSale(fill, None, _proceeds(fill), MIXED_DAY) for fill in sales]
    if buys:
        if basis is not None and all(fill.expenses is not None for fill in buys):
            inventory.basis += sum((fill.gross+fill.expenses for fill in buys),Decimal(0))
        elif basis is not None:
            inventory.basis, inventory.issue = None, BUY_COST
        return []
    output = []
    for fill in sales:
        assigned = basis * fill.quantity / quantity if basis is not None else None
        proceeds = _proceeds(fill)
        output.append(RealizedSale(fill,assigned,proceeds,issue or (SELL_COST if proceeds is None else "已核對")))
    if not remaining:
        inventory.basis, inventory.issue = Decimal(0), ""
    elif basis is not None:
        inventory.basis = basis * remaining / quantity
    return output


def _proceeds(fill):
    return fill.gross - fill.expenses if fill.expenses is not None else None


def realized_sales(rows, *, start=None, end=None):
    """Use all earlier fills for basis and only emit sales inside the selection."""
    inventories = defaultdict(Inventory)
    results = []
    with localcontext() as precision:
        precision.prec = 96
        for (day,currency,symbol), fills in sorted(_group_fills(rows,end).items()):
            settled = _settle_day(inventories[currency,symbol],fills)
            if start is None or day>=start:
                results.extend(sorted(settled,key=lambda sale:sale.fill.operation_id))
    return tuple(results)


def realized_totals(sales):
    buckets = defaultdict(list)
    for sale in sales:
        buckets[sale.fill.currency].append(sale.realized)
    with localcontext() as precision:
        precision.prec = 96
        return tuple((currency,len(values),values.count(None),
                      None if None in values else sum(values,Decimal(0)))
                     for currency,values in sorted(buckets.items()))
