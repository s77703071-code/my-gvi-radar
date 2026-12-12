"""Summarize the signed-in member's recorded portfolio without replaying it into history."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from .asset_exposure import build_asset_exposure
from .asset_state import build_asset_state
from .portfolio_performance_evidence import verify_adjusted_performance
from .portfolio_risk import TAIPEI, allocation_check, cash_budget, drawdown_status, observed_snapshot_values, snapshot_risk


LEDGER_SCOPES = {"雲端投資組合": "cloud", "原有投資組合": "local"}


@dataclass(frozen=True)
class GridPortfolioContext:
    source: str
    total_value: Decimal | None
    complete: bool
    cash_available: Decimal | None
    funding_status: bool | None
    concentration: Decimal | None
    invested_share: Decimal | None
    allocations: tuple[tuple[str, Decimal | None], ...]
    allocation_deviations: tuple[tuple[str, Decimal, Decimal, Decimal, bool], ...]
    last_snapshot_value: Decimal | None
    latest_drawdown: Decimal | None
    maximum_drawdown: Decimal | None
    drawdown_level: str | None
    last_snapshot: str | None
    checked_at: str
    cash_adjusted: bool = False


def grid_portfolio_context(ledger, reserve, *, observed_at=None, performance_archive=None, account_id=None):
    positions, settings, source, snapshots = ledger
    settings = settings or {}
    assets = build_asset_state(positions)
    exposure = build_asset_exposure(positions,assets)
    budget = cash_budget(assets,settings)
    cash_share = exposure.share(assets.cash)
    invested = 1 - cash_share if cash_share is not None else None
    if exposure.denominator is not None and not assets.cash.count:
        invested = Decimal(1)
    peak_symbol = (exposure.share(exposure.symbols[0].valuation)
                   if exposure.symbols and not exposure.unidentified else None)
    observed = observed_at or datetime.now(timezone.utc)
    latest = deepest = stamp = snapshot_value = None
    if performance_archive is not None:
        if source not in LEDGER_SCOPES or type(account_id) is not int or account_id <= 0:
            raise ValueError("目前無法辨識績效證據所屬的投資組合。")
        try:
            current_series = observed_snapshot_values(snapshots)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("目前帳本的快照無法核對。") from error
        key = f"portfolio_research_{LEDGER_SCOPES[source]}_{account_id}"
        evidence = verify_adjusted_performance(performance_archive, key, current_series)
        first, last = evidence.result.points[0], evidence.result.points[-1]
        if (len(current_series) != evidence.snapshots or first.observed_at != current_series[0][0]
                or last.observed_at != current_series[-1][0] or last.observed_at > observed):
            raise ValueError("請從這本投資組合匯出涵蓋全部快照至最新一筆的績效證據。")
        latest, deepest, stamp = last.drawdown_pct, evidence.result.deepest_drawdown_pct, last.observed_at
        snapshot_value = current_series[-1][1]
    else:
        try:
            history = snapshot_risk(snapshots, observed_at=observed)
            if history is None and snapshots:
                series = observed_snapshot_values(snapshots)
                stamp, snapshot_value = series[-1]
        except (KeyError, TypeError, ValueError):
            history = None
        if history:
            latest, deepest, stamp = history.latest_drawdown, history.deepest_drawdown, history.latest_at
            snapshot_value = history.latest_value
    level = drawdown_status(latest, settings) if latest is not None else None
    return GridPortfolioContext(
        source, assets.total.subtotal, assets.total.count > 0 and not assets.total.incomplete,
        budget.available, budget.covers(reserve), peak_symbol, invested,
        tuple((group.label, exposure.share(group.valuation)) for group in exposure.classes),
        allocation_check(exposure,settings), snapshot_value,
        latest, deepest, level, stamp.isoformat() if stamp is not None else None,
        observed.astimezone(TAIPEI).strftime("%Y-%m-%d %H:%M"),
        performance_archive is not None,
    )
