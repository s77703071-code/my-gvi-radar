"""Package the exact assumptions and outcome of an already completed hedge study."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json

from .hedge_study import HEDGE_RULE_VERSION
from .research_handoff import HEDGE_HANDOFF_KEY


@dataclass(frozen=True)
class HedgeEvidence:
    symbol: str
    hedge_symbol: str
    observed_at: str
    grid: bool
    source: str
    evidence: str


def capture_hedge_study(symbol, hedge, pairs, rows, hedge_inputs, currency, budget_status, *,
                        grid_inputs=None, grid_prices=None):
    triggers, allocations, capital, reserve, costs = hedge_inputs
    inputs = {
        "primary": symbol, "hedge": hedge, "currency": currency, "capital": capital, "reserve": reserve,
        "thresholds": triggers, "allocations": allocations, "hedge_cost_pct": costs, "grid": grid_inputs,
        "intervals": [[first.isoformat(), last.isoformat(), float(a).hex(), float(b).hex()]
                      for (first, last), (a, b) in zip(pairs.index, pairs.to_numpy(), strict=True)],
        "grid_prices": None if grid_prices is None else [float(value).hex() for value in grid_prices],
    }
    digest = sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    initial = rows[0]
    lines = [
        f"{symbol}／{hedge}，{currency}，規則版本 {HEDGE_RULE_VERSION}。共同區間 {initial['區間']}，"
        f"{initial['有效區間數']} 個日線變動。資料狀態 {initial['資料狀態']}。",
        f"本金 {capital:,.2f}，避險預留 {reserve:,.2f}，每次成交成本 {costs:g}%。{budget_status}",
        "回撤門檻 " + "／".join(f"{value:g}%" for value in triggers) + "。"
        "四級預留資金使用率 " + "／".join(f"{value:g}%" for value in allocations) + "。",
    ]
    if grid_inputs is not None:
        fee, tax, slip, levels = grid_inputs
        lines += [
            f"網格 {levels} 格，手續費 {fee:g}%，賣出稅 {tax:g}%，滑價 {slip:g}%。"
            f"校準 {initial['校準日期']}，評估 {initial['評估日期']}。",
            *(f"{row['路徑']}期末 {row['期末資產']:,.2f}，最大回撤 {row['最大回撤 %']:.2f}%，"
              f"累計成交成本 {row['累計成交成本']:,.2f}。" for row in rows),
        ]
    else:
        lines.append(
            f"保留現金期末 {initial['保留現金期末']:,.2f}，最大回撤 {initial['保留現金最大回撤 %']:.2f}%。"
            f"避險期末 {initial['避險期末']:,.2f}，最大回撤 {initial['避險最大回撤 %']:.2f}%，"
            f"避險成交成本 {initial['避險成交成本']:,.2f}。"
        )
    lines.append(f"日線與研究設定指紋（SHA-256）{digest}。")
    return HedgeEvidence(symbol, hedge, datetime.now(timezone.utc).isoformat(),
                         grid_inputs is not None, initial["來源"], "\n".join(lines))
