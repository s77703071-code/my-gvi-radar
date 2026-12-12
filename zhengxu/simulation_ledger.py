"""Separate paper and competition cash books from historical replay and real portfolios."""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from enum import Enum
from uuid import UUID

from .asset_state import ledger_number
from .foundation import AccountScope
from .quote_contract import MarketQuote, QuoteKind, QuoteStatus


PAPER_INITIAL_TWD = Decimal("1000000")


class SimulationVenue(str, Enum):
    PAPER = "paper"
    COMPETITION = "competition"


class SimulationSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class SimulationScope:
    owner: AccountScope
    venue: SimulationVenue
    competition_id: UUID | None = None

    def __post_init__(self):
        if not isinstance(self.owner, AccountScope) or self.owner.cloud_id is None:
            raise ValueError("需有已核對的帳號才能建立持久模擬帳戶。")
        if self.venue is SimulationVenue.PAPER and self.competition_id is None:
            return
        if self.venue is SimulationVenue.COMPETITION and isinstance(self.competition_id, UUID):
            return
        raise ValueError("模擬帳戶環境或比賽範圍不正確。")


@dataclass(frozen=True)
class CreditEvent:
    reward_id: UUID
    amount: Decimal


@dataclass(frozen=True)
class SimulatedFill:
    operation_id: UUID
    side: SimulationSide
    quantity: int
    quote: MarketQuote
    execution_price: Decimal
    commission: Decimal
    tax: Decimal

    @property
    def gross(self):
        return self.execution_price * self.quantity


@dataclass(frozen=True)
class SimulationValuation:
    cash: Decimal
    total_contributed: Decimal
    equity: Decimal | None
    investment_gain: Decimal | None
    missing_symbols: tuple[str, ...]


def _usable_quote(quote, currency, day):
    return (
        isinstance(quote, MarketQuote) and quote.status is QuoteStatus.AVAILABLE
        and quote.kind is QuoteKind.OFFICIAL_CLOSE
        and quote.currency == currency and type(quote.as_of) is date and quote.as_of == day
    )


@dataclass(frozen=True)
class SimulationLedger:
    scope: SimulationScope
    currency: str
    initial_capital: Decimal
    cash: Decimal
    positions: tuple[tuple[str, int], ...] = ()
    credits: tuple[CreditEvent, ...] = ()
    fills: tuple[SimulatedFill, ...] = ()

    @classmethod
    def start(cls, scope, *, competition_capital=None):
        if not isinstance(scope, SimulationScope):
            raise ValueError("模擬帳戶範圍無效。")
        if scope.venue is SimulationVenue.PAPER:
            if competition_capital is not None:
                raise ValueError("常駐模擬使用固定初始本金。")
            capital = PAPER_INITIAL_TWD
        else:
            capital = ledger_number(competition_capital)
            if capital is None or capital <= 0:
                raise ValueError("賽事須指定正的起始本金。")
        return cls(scope, "TWD", capital, capital)

    def credit_reward(self, reward_id, amount):
        """Record an already approved reward from its verified server-side event."""
        amount = ledger_number(amount)
        if self.scope.venue is not SimulationVenue.PAPER:
            raise ValueError("獎勵本金只能注入常駐模擬帳戶。")
        if not isinstance(reward_id, UUID) or amount is None or amount <= 0:
            raise ValueError("獎勵識別或金額無效。")
        previous = next((entry for entry in self.credits if entry.reward_id == reward_id), None)
        if previous is not None:
            if previous.amount != amount:
                raise ValueError("獎勵識別已對應其他金額。")
            return self
        return replace(self, cash=self.cash + amount, credits=(*self.credits, CreditEvent(reward_id, amount)))

    def execute(self, operation_id, side, quantity, quote, trading_day, *, commission_rate, sell_tax_rate, slippage_rate):
        if not isinstance(operation_id, UUID) or not isinstance(side, SimulationSide):
            raise ValueError("模擬交易識別或方向無效。")
        if type(quantity) is not int or quantity < 1:
            raise ValueError("請輸入正整數股數。")
        rates = tuple(ledger_number(raw) for raw in (commission_rate, sell_tax_rate, slippage_rate))
        if any(rate is None or not 0 <= rate < 1 for rate in rates) or rates[0] + rates[1] >= 1:
            raise ValueError("請核對模擬手續費、交易稅及滑價設定。")
        if type(trading_day) is not date or not _usable_quote(quote, self.currency, trading_day):
            raise ValueError("此交易日沒有同幣別的正式收盤價可供模擬。")

        buying = side is SimulationSide.BUY
        direction = 1 if buying else -1
        commission, tax, slippage = rates
        price = quote.price * (1 + direction * slippage)
        gross = price * quantity
        fill = SimulatedFill(operation_id, side, quantity, quote, price, gross * commission,
                             Decimal(0) if buying else gross * tax)
        previous = next((entry for entry in self.fills if entry.operation_id == operation_id), None)
        if previous is not None:
            if previous != fill:
                raise ValueError("這個交易識別已對應另一筆委託。")
            return self

        positions = dict(self.positions)
        shares = positions.get(quote.symbol, 0) + quantity * direction
        cash = self.cash - fill.gross * direction - fill.commission - fill.tax
        if shares < 0:
            raise ValueError("賣出股數超過模擬持倉。")
        if cash < 0:
            raise ValueError("模擬資金不足。")
        if shares:
            positions[quote.symbol] = shares
        else:
            positions.pop(quote.symbol, None)
        return replace(self, cash=cash, positions=tuple(sorted(positions.items())), fills=(*self.fills, fill))

    def value(self, quotes, trading_day):
        contributed = self.initial_capital + sum((entry.amount for entry in self.credits), Decimal(0))
        equity = self.cash
        missing = []
        for symbol, quantity in self.positions:
            quote = quotes.get(symbol)
            if not _usable_quote(quote, self.currency, trading_day) or quote.symbol != symbol:
                missing.append(symbol)
            else:
                equity += quote.price * quantity
        return SimulationValuation(
            cash=self.cash, total_contributed=contributed,
            equity=None if missing else equity,
            investment_gain=None if missing else equity - contributed, missing_symbols=tuple(missing),
        )
