"""Deterministic, read-only satellite-grid position-sizing and stress scenarios.

Amounts must share one currency and use the same mark/as-of. Use percentages in
percentage points (5 = 5%). No leverage, external orders, or cash-flow forecasts.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, localcontext
import re

HUNDRED = Decimal(100)
CENT = Decimal("0.01")
SHOCK_20 = Decimal("0.20")
SHOCK_30 = Decimal("0.30")
SYMBOL = re.compile(r"[A-Z0-9^][A-Z0-9.=^\-]{0,23}")


@dataclass(frozen=True)
class Position:
    symbol: str
    tier: str
    value: float  # Current marked value, not historical cost.


@dataclass(frozen=True)
class Portfolio:
    total_capital: float  # Current marked positions plus free cash.
    max_drawdown_pct: float  # Ceiling for modelled scenarios, not a guarantee.
    single_satellite_pct: float = 5
    total_satellite_pct: float = 20
    positions: tuple[Position, ...] = ()


@dataclass(frozen=True)
class Candidate:
    symbol: str
    price: float
    lower: float
    upper: float
    roe: float | None = None
    fcf: float | None = None
    institutions: float | None = None  # Signed, sourced net shares. Zero is valid data.
    expense_pct: float = 1  # User-editable conservative provision, not a fee quote.
    volatility_pct: float | None = None  # Explicit 20-day risk proxy in percentage points (e.g. close volatility or ATR / close).


@dataclass(frozen=True)
class Assessment:
    status: str  # eligible | watch | blocked
    reasons: tuple[str, ...]
    available_cash: float
    max_investment: float  # Estimated incremental notional plus provision.
    max_shares: int
    notional: float
    expense: float
    band_loss_pct: float  # This candidate, including same-symbol existing position.
    zero_loss_pct: float  # Same candidate cohort at zero, plus new expense.
    worst_case_pct: float  # All satellites at zero; core down 30%; not maximum possible.
    all_zero_pct: float  # All stock exposure at zero; disclosed, not the sizing ceiling.
    core_value: float
    satellite_value: float  # Projected, after sizing.
    projected_cash: float
    volatility_size_multiplier: float  # 1 when no volatility was supplied; otherwise at most 1.
    shock_20_pct: float   # Projected all-stock scenario including estimated expense.
    shock_30_pct: float


def _decimal(value, description, *, minimum=None, maximum=None):
    if value is None or isinstance(value, bool):
        raise ValueError(f"{description}必須為有限數值")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{description}必須為有限數值") from None
    if not number.is_finite() or abs(number) > Decimal("1e15"):
        raise ValueError(f"{description}必須為有限數值且不得超過 10^15")
    if ((minimum is not None and number < minimum)
            or (maximum is not None and number > maximum)):
        raise ValueError(f"{description}超出範圍")
    return number


def _symbol(value):
    if not isinstance(value, str) or not SYMBOL.fullmatch(value.strip().upper()):
        raise ValueError("股票代碼格式無效")
    return value.strip().upper()


def _available_evidence(value):
    try:
        _decimal(value, "證據")
    except ValueError:
        return False
    return True


def assess_satellite(portfolio: Portfolio, candidate: Candidate) -> Assessment:
    """Size one hypothetical addition against cash, concentration and scenario limits.

    If supplied, 20-day daily volatility above 2% scales down the maximum total
    same-symbol sleeve (no volatility estimate is inferred from a price band).
    Check the incremental candidate together with all existing satellites: all
    satellite value can drop to zero together while core positions fall 30%.
    A stop or a lower grid boundary does not cap real loss (e.g., a gap down).
    Position costs are included in both cash and stress calculations.
    """
    with localcontext() as ctx:
        ctx.prec = 40
        return _assess_satellite(portfolio, candidate)


def _assess_satellite(portfolio, candidate):
    zero = Decimal(0)
    capital = _decimal(portfolio.total_capital, "總資金", minimum=CENT)
    budget_pct = _decimal(portfolio.max_drawdown_pct, "回撤上限", minimum=zero, maximum=HUNDRED)
    single_pct = _decimal(portfolio.single_satellite_pct, "單檔衛星上限", minimum=zero, maximum=HUNDRED)
    total_pct = _decimal(portfolio.total_satellite_pct, "衛星總上限", minimum=single_pct, maximum=HUNDRED)
    price = _decimal(candidate.price, "參考價格", minimum=CENT)
    lower = _decimal(candidate.lower, "網格下緣", minimum=zero)
    upper = _decimal(candidate.upper, "網格上緣", minimum=CENT)
    expense_pct = _decimal(candidate.expense_pct, "成本預留", minimum=zero, maximum=HUNDRED)
    volatility = (None if candidate.volatility_pct is None else
                  _decimal(candidate.volatility_pct, "20 日波動率", minimum=zero))
    multiplier = (Decimal(2) / volatility if volatility is not None and volatility > 2
                  else Decimal(1))
    if lower >= upper:
        raise ValueError("網格下緣必須低於上緣")
    symbol = _symbol(candidate.symbol)

    core = satellite = existing_candidate = zero
    existing = {}
    for position in portfolio.positions:
        name = _symbol(position.symbol)
        if name in existing:
            raise ValueError(f"既有組合有重複代碼：{name}")
        value = _decimal(position.value, "既有曝險", minimum=zero)
        existing[name] = (position.tier, value)
        if position.tier == "core":
            core += value
        elif position.tier == "satellite":
            satellite += value
            if name == symbol:
                existing_candidate = value
        elif position.tier != "watch" or value != 0:
            raise ValueError("觀察標的不得有持倉；請將實際曝險正確列為核心或衛星")

    invested = core + satellite
    if invested > capital:
        raise ValueError("現有持倉大於總資金；此試算不支援借款或槓桿")
    cash = capital - invested
    budget = capital * budget_pct / HUNDRED
    single_limit, total_limit = capital * single_pct / HUNDRED, capital * total_pct / HUNDRED
    base_stress = core * SHOCK_30 + satellite
    losses_per_unit = (expense_pct / HUNDRED) * price

    missing = [name for name, evidence in (
        ("ROE", candidate.roe), ("自由現金流", candidate.fcf), ("法人籌碼", candidate.institutions)
    ) if not _available_evidence(evidence)]
    blockers = []
    if "自由現金流" not in missing and _decimal(candidate.fcf, "自由現金流") <= 0:
        blockers.append("已核對自由現金流為零或負值，不提供投入金額")
    if not lower < price <= upper:
        blockers.append("參考價格不在有效網格內")
    if existing.get(symbol, ("watch", zero))[0] == "core":
        blockers.append("已有同檔核心部位，不得再列為衛星")
    if satellite > total_limit:
        blockers.append("既有衛星總額已超限")
    if any(tier == "satellite" and value > single_limit for tier, value in existing.values()):
        blockers.append("既有衛星有單檔超限")
    if base_stress > budget:
        blockers.append("既有部位在試算壓力情境已超過回撤上限")

    qty = 0
    if not missing and not blockers:
        # Caps apply to stock exposure before fees. Cash and zero-value scenario
        # also cover the rounded cost provision. Decrement at most once when
        # ceiling the total provision adds less than one cent.
        unit_cost = price + losses_per_unit
        qty_cap = min(cash / unit_cost, (budget - base_stress) / unit_cost,
                      (total_limit - satellite) / price, (single_limit * multiplier - existing_candidate) / price)
        qty = max(0, int(qty_cap.to_integral_value(rounding=ROUND_FLOOR)))
        while qty > 0:
            expense = (losses_per_unit * qty).quantize(CENT, rounding=ROUND_CEILING)
            cost = price * qty + expense
            if cost <= cash and base_stress + cost <= budget:
                break
            qty -= 1
        if not qty:
            blockers.append("剩餘現金、衛星上限或壓力預算不足以容納一股")

    notional = price * qty
    expense = (losses_per_unit * qty).quantize(CENT, rounding=ROUND_CEILING)
    cost = notional + expense
    cohort = existing_candidate + notional
    band = cohort * max(zero, (price - lower) / price) + expense
    pct = lambda loss: float(loss / capital * HUNDRED)
    reasons = tuple((["資料不足，僅觀察：缺 " + "、".join(missing)] if missing else []) + blockers)
    return Assessment(
        status="watch" if missing else "blocked" if blockers else "eligible",
        reasons=reasons,
        available_cash=float(cash), max_investment=float(cost), max_shares=qty,
        notional=float(notional), expense=float(expense), band_loss_pct=pct(band),
        zero_loss_pct=pct(cohort + expense), worst_case_pct=pct(base_stress + cost),
        all_zero_pct=pct(invested + cost), core_value=float(core),
        satellite_value=float(satellite + notional), projected_cash=float(cash - cost),
        volatility_size_multiplier=float(multiplier),
        shock_20_pct=pct((invested + notional) * SHOCK_20 + expense),
        shock_30_pct=pct((invested + notional) * SHOCK_30 + expense),
    )
