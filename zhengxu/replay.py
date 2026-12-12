"""Historical replay with orders executing on the next available candle."""

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from .asset_state import ledger_number
from .foundation import AccountScope
from .taiwan_short_status import STOCK, ShortSaleStatus


TWSE_LOCAL = ZoneInfo("Asia/Taipei")
TWSE_REPLAY_LOT = 1000


class ReplaySide(str, Enum):
    BUY = "買入"
    SELL = "賣出"
    SHORT = "賣出做空"
    COVER = "買回空單"

    @property
    def buys(self):
        return self in (ReplaySide.BUY, ReplaySide.COVER)


@dataclass(frozen=True)
class ReplayBar:
    day: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    def __post_init__(self):
        prices = (self.open, self.high, self.low, self.close)
        if type(self.day) is not date or any(
            not isinstance(value, Decimal) or not value.is_finite() or value <= 0 for value in prices
        ):
            raise ValueError("重播 K 線日期或價格無效。")
        if self.high < max(self.open, self.close, self.low) or self.low > min(self.open, self.close):
            raise ValueError("重播 K 線的高低價與開收盤不一致。")


@dataclass(frozen=True)
class ReplayOrder:
    side: ReplaySide
    quantity: int
    submitted_on: date
    reason: str = ""
    forced: bool = False


@dataclass(frozen=True)
class ReplayEvent:
    order: ReplayOrder
    processed_on: date
    price: Decimal | None
    fees: Decimal | None
    tax: Decimal | None
    rejection: str | None = None


@dataclass(frozen=True)
class BorrowCharge:
    from_day: date
    through_day: date
    amount: Decimal


@dataclass(frozen=True)
class ReplayCashDistribution:
    day: date
    shares: int
    per_share: Decimal
    amount: Decimal


@dataclass(frozen=True)
class ReplayBorrowQuote:
    day: date
    observed_at: datetime
    max_new_shares: int
    annual_rate: Decimal
    reference_price: Decimal | None
    source: str

    def __post_init__(self):
        if (type(self.day) is not date or type(self.max_new_shares) is not int
                or not 0 <= self.max_new_shares <= 1_000_000_000 or not _valid_rate(self.annual_rate)
                or not self.source or len(self.source)>100
                or (self.reference_price is not None and
                    (not isinstance(self.reference_price,Decimal) or not self.reference_price.is_finite()
                     or self.reference_price<=0))):
            raise ValueError("券源股數、借券費率、平盤參考價或來源無效。")
        if not isinstance(self.observed_at,datetime) or self.observed_at.utcoffset() is None:
            raise ValueError("券源資料須提供含時區的觀察時間。")
        local = self.observed_at.astimezone(TWSE_LOCAL)
        if local.date()!=self.day or local.time()>=time(9):
            raise ValueError("券源資料須在當日開盤前取得。")


@dataclass(frozen=True)
class ReplayBorrowUse:
    day: date
    requested_shares: int
    accepted: bool
    quote: ReplayBorrowQuote | None
    exchange: ShortSaleStatus | None


def _valid_rate(rate):
    return isinstance(rate, Decimal) and rate.is_finite() and Decimal(0) <= rate < Decimal(1)


@dataclass(frozen=True)
class ShortRules:
    initial_margin: Decimal
    maintenance_margin: Decimal
    max_exposure: Decimal
    stop_loss: Decimal
    annual_borrow_rate: Decimal

    def __post_init__(self):
        if not all(isinstance(value, Decimal) and value.is_finite() for value in (
            self.initial_margin, self.maintenance_margin, self.max_exposure,
            self.stop_loss, self.annual_borrow_rate,
        )):
            raise ValueError("請填寫有效的做空訓練參數。")
        if (not 0 < self.maintenance_margin <= self.initial_margin <= 1
                or not 0 < self.max_exposure <= 5 or not 0 < self.stop_loss <= 1
                or not _valid_rate(self.annual_borrow_rate)):
            raise ValueError("做空保證金、曝險、停損或借券費設定無效。")


@dataclass(frozen=True)
class ReplayRules:
    commission_rate: Decimal
    sell_tax_rate: Decimal
    slippage_rate: Decimal
    short: ShortRules | None = None

    def __post_init__(self):
        if not all(_valid_rate(rate) for rate in (self.commission_rate, self.sell_tax_rate, self.slippage_rate)):
            raise ValueError("請輸入介於 0% 與 100% 之間的交易成本。")
        if self.commission_rate + self.sell_tax_rate >= 1:
            raise ValueError("賣出手續費與交易稅合計須低於 100%。")
        if self.short is not None and not isinstance(self.short, ShortRules):
            raise ValueError("做空訓練規則無效。")


@dataclass(frozen=True)
class ReplayState:
    replay_id: UUID
    owner: AccountScope
    symbol: str
    currency: str
    initial_capital: Decimal
    cash: Decimal
    rules: ReplayRules
    candles: tuple[ReplayBar, ...]
    cursor: int = 0
    shares: int = 0
    pending: ReplayOrder | None = None
    activity: tuple[ReplayEvent, ...] = ()
    short_price: Decimal | None = None
    borrow_charges: tuple[BorrowCharge, ...] = ()
    terminal_alert: str | None = None
    borrow_quotes: tuple[ReplayBorrowQuote, ...] | None = None
    open_loans: tuple[tuple[int, Decimal], ...] = ()
    borrow_checks: tuple[ReplayBorrowUse, ...] = ()
    cash_distributions: tuple[ReplayCashDistribution, ...] = ()
    accrued_dividends: Decimal = Decimal(0)

    @classmethod
    def start(cls, owner, symbol, currency, capital, rules, candles, *, borrow_quotes=None):
        capital = ledger_number(capital)
        if capital is None or capital <= 0:
            raise ValueError("重播本金必須大於零。")
        if not isinstance(owner, AccountScope) or not symbol or not currency:
            raise ValueError("需要帳號、標的與幣別才能開始重播。")
        if not isinstance(rules, ReplayRules):
            raise ValueError("需要指定重播交易成本。")
        candles = tuple(candles)
        if len(candles) < 2 or any(not isinstance(candle, ReplayBar) for candle in candles):
            raise ValueError("至少需要兩根有效 K 線。")
        if any(before.day >= after.day for before, after in zip(candles, candles[1:])):
            raise ValueError("重播 K 線日期必須唯一且按時間排序。")
        if borrow_quotes is not None:
            borrow_quotes = tuple(borrow_quotes)
            if (currency!="TWD" or not STOCK.fullmatch(symbol) or rules.short is None or not borrow_quotes
                    or not all(isinstance(quote,ReplayBorrowQuote) for quote in borrow_quotes)):
                raise ValueError("匯入券源僅適用於有做空風控的上市普通股。")
            dates = {quote.day for quote in borrow_quotes}
            if len(dates)!=len(borrow_quotes) or not dates.issubset(bar.day for bar in candles):
                raise ValueError("券源日期重複或未包含於重播日線。")
        return cls(uuid4(), owner, symbol, currency, capital, capital, rules, candles, borrow_quotes=borrow_quotes)

    @property
    def completed(self):
        return self.cursor + 1 == len(self.candles)

    @property
    def visible_candles(self):
        return self.candles[:self.cursor + 1]

    @property
    def equity(self):
        return self.cash + self.shares * self.candles[self.cursor].close + self.accrued_dividends

    @property
    def short_exposure(self):
        return max(0, -self.shares) * self.candles[self.cursor].close

    @property
    def allowed_sides(self):
        if self.shares > 0:
            return (ReplaySide.BUY, ReplaySide.SELL)
        if self.shares < 0:
            return (ReplaySide.SHORT, ReplaySide.COVER)
        return (ReplaySide.BUY, ReplaySide.SHORT) if self.rules.short else (ReplaySide.BUY,)

    def queue(self, side, quantity, reason=""):
        if self.completed or self.pending is not None:
            raise ValueError("目前無法新增重播委託。")
        if not isinstance(side, ReplaySide) or type(quantity) is not int or quantity <= 0:
            raise ValueError("委託方向及股數無效。")
        if side is ReplaySide.SELL and quantity > self.shares:
            raise ValueError("超過持有股數。")
        if side is ReplaySide.COVER and quantity > -self.shares:
            raise ValueError("超過空單股數。")
        if side not in self.allowed_sides:
            raise ValueError("目前設定或部位不允許這個委託方向。")
        if self.borrow_quotes is not None and side in (ReplaySide.SHORT,ReplaySide.COVER) and quantity % TWSE_REPLAY_LOT:
            raise ValueError("上市股票借券重播使用每張 1,000 股。")
        if not isinstance(reason, str) or len(reason) > 300:
            raise ValueError("委託理由最多可填 300 字。")
        order = ReplayOrder(side, quantity, self.candles[self.cursor].day, reason.strip())
        return replace(self, pending=order)

    @property
    def next_short_check_day(self):
        if (self.borrow_quotes is not None and not self.completed and self.pending is not None
                and self.pending.side is ReplaySide.SHORT):
            return self.candles[self.cursor + 1].day
        return None

    @property
    def next_distribution_window(self):
        if self.borrow_quotes is not None and self.shares and not self.completed:
            return self.candles[self.cursor].day + timedelta(days=1), self.candles[self.cursor + 1].day
        return None

    def advance(self, *, short_status=None, cash_distributions=None):
        if self.completed:
            return self
        cursor = self.cursor + 1
        previous, candle = self.candles[self.cursor], self.candles[cursor]
        cash, borrow_charges = self.cash, self.borrow_charges
        accrued_dividends, distribution_events = self.accrued_dividends, self.cash_distributions
        window = self.next_distribution_window
        if window is not None:
            if cash_distributions is None:
                raise ValueError("下一段有未確認的股息資料，重播暫停。")
            start,end = window
            for day,per_share in sorted(cash_distributions.items()):
                if (type(day) is not date or not start<=day<=end or not isinstance(per_share,Decimal)
                        or not per_share.is_finite() or per_share<=0):
                    raise ValueError("重播股息的日期或金額無法核對。")
                amount = self.shares * per_share
                distribution_events = (*distribution_events,ReplayCashDistribution(day,self.shares,per_share,amount))
                if amount>0:
                    accrued_dividends += amount
                else:
                    cash += amount
        if self.shares < 0:
            daily_rate_shares = (sum((quantity * rate for quantity,rate in self.open_loans),Decimal(0))
                                 if self.borrow_quotes is not None else -self.shares * self.rules.short.annual_borrow_rate)
            days = (candle.day - previous.day).days
            fee = daily_rate_shares * previous.close * days / Decimal(365)
            if fee:
                cash -= fee
                borrow_charges = (*borrow_charges, BorrowCharge(previous.day, candle.day, fee))
        state = replace(self,cursor=cursor,pending=None,cash=cash,borrow_charges=borrow_charges,
                        cash_distributions=distribution_events,accrued_dividends=accrued_dividends)
        if self.pending is not None:
            state = state._execute(self.pending,short_status)
        return state._mark_short_risk()

    def _execute(self, order, short_status):
        candle = self.candles[self.cursor]
        buying = order.side.buys
        direction = 1 if buying else -1
        price = candle.open * (1 + direction * self.rules.slippage_rate)
        gross = price * order.quantity
        fees = gross * self.rules.commission_rate
        tax = Decimal(0) if buying else gross * self.rules.sell_tax_rate
        cash = self.cash - direction * gross - fees - tax
        shares = self.shares + direction * order.quantity
        rejection, short_price = None, self.short_price
        borrowed = self.open_loans
        checks = self.borrow_checks
        if order.side is ReplaySide.SHORT:
            exposure = -shares * candle.open
            equity = cash - exposure
            short = self.rules.short
            quote = None
            if self.borrow_quotes is not None:
                quote = next((item for item in self.borrow_quotes if item.day==candle.day),None)
                scoped_status = (short_status if isinstance(short_status,ShortSaleStatus)
                                 and short_status.symbol==self.symbol and short_status.day==candle.day else None)
                rejection = _short_sale_restriction(quote,scoped_status,order,price)
            if rejection is None and (equity <= 0 or equity < exposure * short.initial_margin):
                rejection = "開倉後權益不足以負擔初始保證金"
            elif rejection is None and exposure > equity * short.max_exposure:
                rejection = "超出空單曝險上限"
            if self.borrow_quotes is not None:
                checks = (*checks, ReplayBorrowUse(candle.day,order.quantity,rejection is None,quote,scoped_status))
            if rejection is None:
                previous_gross = -self.shares * short_price if self.shares < 0 else Decimal(0)
                short_price = (previous_gross + gross) / -shares
                if quote is not None:
                    borrowed = (*borrowed,(order.quantity,quote.annual_rate))
        elif order.side is ReplaySide.BUY and cash < 0:
            rejection = "成交時可用現金不足"
        elif shares == 0:
            short_price = None
        if order.side is ReplaySide.COVER and borrowed:
            borrowed = _return_borrowed_shares(borrowed,order.quantity)
        if rejection:
            event = ReplayEvent(order, candle.day, None, None, None, rejection)
            return replace(self, activity=(*self.activity, event),borrow_checks=checks)
        event = ReplayEvent(order, candle.day, price, fees, tax)
        return replace(self,cash=cash,shares=shares,short_price=short_price,activity=(*self.activity,event),
                       open_loans=borrowed,borrow_checks=checks)

    def _mark_short_risk(self):
        if self.shares >= 0:
            return self
        candle = self.candles[self.cursor]
        short = self.rules.short
        reason = None
        if self.equity - self.accrued_dividends < self.short_exposure * short.maintenance_margin:
            reason = "收盤時空單低於維持保證金"
        elif candle.close >= self.short_price * (1 + short.stop_loss):
            reason = "收盤時達到空單停損條件"
        if reason is None:
            return self
        if self.completed:
            return replace(self, terminal_alert=reason)
        cover = ReplayOrder(ReplaySide.COVER, -self.shares, candle.day, reason, forced=True)
        return replace(self, pending=cover)


def _return_borrowed_shares(loans, quantity):
    remaining = []
    for shares,rate in loans:
        returned = min(shares,quantity)
        quantity -= returned
        if shares>returned:
            remaining.append((shares-returned,rate))
    return tuple(remaining)


def _short_sale_restriction(quote, exchange, order, price):
    method = exchange.trading_method if exchange else None
    if method and method.day==exchange.day and method.full_delivery:
        return "成交日標的為分盤集合競價" if method.periodic_auction else "成交日標的為全額交割"
    if exchange is None or not exchange.listed:
        return "成交日的證交所借券賣出規則無法核對"
    if exchange.borrow_sale_suspended:
        return "成交日暫停借券賣出"
    if quote is None or order.quantity>quote.max_new_shares:
        return "成交日缺券源或超過可新增借券股數"
    if method is None or method.day!=exchange.day:
        return "成交日的證交所變更交易名單無法核對"
    cap = exchange.market_limit
    if cap is None or cap.trade_day!=exchange.day:
        return "成交日的證交所市場借券賣出上限無法核對"
    if order.quantity>cap.shares:
        return "委託股數超過證交所公布的借券賣出上限"
    if exchange.below_reference_restricted and (quote.reference_price is None or price<quote.reference_price):
        return "成交日有平盤限制，試算價格或參考價不符"
    return None
