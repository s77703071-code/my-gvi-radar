"""Point-in-time interface for manual and versioned structure annotations."""

from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Protocol

import pandas as pd

from .research_strategy_evidence import json_bytes
from .structure_bars import LEVELS, StructureBars


SCHEMA = 1
MANUAL_VERSION = "manual-1"
KINDS = {"initial_box":"初箱","secondary_box":"次箱","correction_box":"末段修正箱","wave":"波段"}


@dataclass(frozen=True)
class StructureEvent:
    symbol: str
    interval: str
    kind: str
    ma_level: int
    anchor_start: str
    anchor_end: str
    start_price: str
    end_price: str
    data_observed_at: str
    recorded_at: str
    rule_version: str
    input_sha256: str

    def record(self):
        fields = {"schema":SCHEMA, **asdict(self)}
        return {**fields,"event_sha256":sha256(json_bytes(fields)).hexdigest()}


class StructureEngine(Protocol):
    rule_version: str

    def events(self, symbol: str, evidence: StructureBars) -> tuple[StructureEvent, ...]:
        """Return events confirmed by the observation time."""


def _price(value):
    try:
        numeric = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError("請填寫有效價格。") from error
    if not numeric.is_finite() or numeric<=0 or numeric>1_000_000_000:
        raise ValueError("請填寫有效價格。")
    return numeric


def record_manual_structure(symbol, evidence, *, kind, ma_level, start, end, start_price, end_price,
                            recorded_at=None):
    if kind not in KINDS or ma_level not in LEVELS[evidence.interval]:
        raise ValueError("此 K 線不支援所選箱體類型或均線級數。")
    start, end = map(pd.Timestamp,(start,end))
    completed = evidence.bars["Close"].dropna().index
    if start not in completed or end not in completed or end<=start or end>evidence.observed_at:
        raise ValueError("標註須選擇已完成的起訖 K 線。")
    within = evidence.bars.loc[start:end,"Close"]
    if within.isna().any():
        raise ValueError("標註期間有缺漏 K 線。")
    first, last = _price(start_price),_price(end_price)
    if kind!="wave" and last<=first:
        raise ValueError("箱頂價格須高於箱底。")
    recorded = pd.Timestamp.now(tz="UTC") if recorded_at is None else pd.Timestamp(recorded_at)
    if pd.isna(recorded) or recorded.tz is None or recorded<evidence.observed_at:
        raise ValueError("標註記錄時間不得早於行情查核時間。")
    return StructureEvent(
        symbol,evidence.interval,kind,ma_level,start.isoformat(),end.isoformat(),
        format(first.normalize(),"f"),format(last.normalize(),"f"),
        evidence.observed_at.isoformat(),recorded.isoformat(),MANUAL_VERSION,evidence.source_sha256,
    )


def available_structure_events(events, *, symbol, interval, observed_at):
    observed = pd.Timestamp(observed_at)
    if pd.isna(observed) or observed.tz is None:
        raise ValueError("結構回放需要含時區的查核時間。")
    return tuple(event for event in events if event.symbol==symbol and event.interval==interval
                 and pd.Timestamp(event.recorded_at)<=observed)
