"""Freeze original screening rules, numerical evidence, and risk findings."""

from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
from numbers import Real

from .radar_risk import risk_status
from .radars import RADAR_THRESHOLDS
from .research_handoff import RADAR_HANDOFF_KEY


RADAR_VERSION = "1"
RADAR_EVIDENCE_KEY = "workbench_radar_evidence"
RADAR_NAMES = ("GVI 價值","動能突破","QARP 現金流")


def _observed(value):
    return float(value) if isinstance(value,Real) and not isinstance(value,bool) and isfinite(value) else None


@dataclass(frozen=True)
class RadarEvidence:
    symbol: str
    timeframe: str
    observed_at: str
    dates: str
    chosen: tuple[bool, bool, bool]
    values: tuple
    checks: tuple
    findings: tuple
    previous_momentum: float | None = None
    exploration: str | None = None
    exploration_tolerance: float | None = None

    @property
    def decision(self):
        selected = [outcome for enabled,outcome in zip(self.chosen,self.checks,strict=True) if enabled]
        if not selected or "資料不足" in selected:
            return "資料待補"
        if "未達條件" in selected:
            return "未達選定條件"
        if self.findings:
            return "達條件，風險待查"
        return "達選定條件"

    def evidence_text(self):
        rules = RADAR_THRESHOLDS
        gvi, momentum, fcf, peg = ("缺資料" if v is None else f"{v:.4f}" for v in self.values)
        factor_text = f"GVI {gvi}（≥{rules['gvi']}），動能 {momentum}%（≥{rules['momentum']}%），"
        factor_text += f"FCF {fcf}%（≥{rules['fcf']}%），PEG {peg}（≤{rules['peg']}）。"
        checked = "、".join(name for name,enabled in zip(RADAR_NAMES,self.chosen,strict=True) if enabled)
        reasons = "；".join(f"{item.reason}（{item.source}）" for item in self.findings)
        text = (
            f"雷達規則 v{RADAR_VERSION} · {self.timeframe} · 原行情日期 {self.dates}。"
            f"選定 {checked}。{factor_text} 風險 {risk_status(self.findings)}。{reasons}"
        )
        if self.exploration is None:
            return text
        source = "程式預檢" if self.exploration == "資料不足" else "AI 機會標籤（已核對）"
        threshold = "" if self.exploration_tolerance is None else f" 解讀相對差距 {self.exploration_tolerance:g}%。"
        return f"{text} {source}為「{self.exploration}」。{threshold}"


def capture_radar(symbol,timeframe,dates,chosen,values,findings,previous_momentum=None):
    gvi,momentum,fcf,peg = (_observed(raw) for raw in values)
    thresholds = RADAR_THRESHOLDS
    matches = (
        None if gvi is None else gvi>=thresholds["gvi"],
        None if momentum is None else momentum>=thresholds["momentum"],
        None if fcf is None or peg is None else fcf>=thresholds["fcf"] and peg<=thresholds["peg"],
    )
    checks = tuple("資料不足" if match is None else "達條件" if match else "未達條件" for match in matches)
    return RadarEvidence(
        symbol,timeframe,datetime.now(timezone.utc).isoformat(),dates,tuple(chosen),
        (gvi,momentum,fcf,peg),checks,tuple(findings),_observed(previous_momentum),
    )
