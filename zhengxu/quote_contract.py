"""Public quote metadata shared by research modules."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum


class QuoteKind(str, Enum):
    CHART_BAR = "chart_bar"
    OFFICIAL_CLOSE = "official_close"


class QuoteStatus(str, Enum):
    AVAILABLE = "available"
    LAST_VALID = "last_valid"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class MarketQuote:
    symbol: str
    source: str
    kind: QuoteKind
    status: QuoteStatus
    price: Decimal | None = None
    as_of: date | datetime | None = None
    currency: str | None = None
    retrieved_at: datetime | None = None
    listing_market: str | None = None
    published_at: datetime | None = None

    @property
    def market(self):
        if self.listing_market is not None:
            return self.listing_market
        if self.symbol.endswith(".TW"):
            return "TWSE"
        if self.symbol.endswith(".TWO"):
            return "TPEx"
        return None

    def __post_init__(self):
        if self.status is QuoteStatus.UNAVAILABLE:
            if any(value is not None for value in (self.price, self.as_of, self.retrieved_at, self.published_at)):
                raise ValueError("An unavailable quote cannot have observation values")
        elif (self.price is None or not self.price.is_finite() or self.price <= 0
              or self.as_of is None):
            raise ValueError("An available quote needs a positive price and observation time")
