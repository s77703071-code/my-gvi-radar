"""Portfolio returns from value observations and explicit external transfers."""

import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, localcontext
from io import StringIO
import re

from .portfolio_risk import TAIPEI


FLOW_COLUMNS = ("reference", "occurred_at", "external_twd", "value_before_twd", "value_after_twd")
MAX_FLOW_BYTES = 256 * 1024
MAX_FLOWS = 2000
MONEY = re.compile(r"[+-]?[0-9]{1,14}(?:\.[0-9]{1,2})?")
METHOD_VERSION = "TWR-1"


@dataclass(frozen=True)
class ExternalFlow:
    reference: str
    occurred_at: datetime
    external_twd: Decimal
    value_before_twd: Decimal
    value_after_twd: Decimal

    def __post_init__(self):
        if (self.occurred_at.tzinfo is None or self.external_twd == 0
                or self.value_before_twd<=0 or self.value_after_twd<=0
                or self.value_before_twd + self.external_twd != self.value_after_twd):
            raise ValueError("Invalid external flow")


@dataclass(frozen=True)
class PerformancePoint:
    observed_at: datetime
    normalized_value: Decimal
    drawdown_pct: Decimal


@dataclass(frozen=True)
class AdjustedPerformance:
    points: tuple[PerformancePoint, ...]
    deposits_twd: Decimal
    withdrawals_twd: Decimal

    @property
    def total_return_pct(self):
        return self.points[-1].normalized_value - 100

    @property
    def deepest_drawdown_pct(self):
        return max(point.drawdown_pct for point in self.points)


def read_external_flows(payload):
    if not payload or len(payload)>MAX_FLOW_BYTES:
        raise ValueError("請使用 256 KB 以內的 UTF-8 入出金 CSV。")
    try:
        handle = StringIO(payload.decode("utf-8-sig"), newline="")
        reader = csv.reader(handle, strict=True)
        if tuple(next(reader, ())) != FLOW_COLUMNS:
            raise ValueError("CSV 欄名或順序不符合範本。")
        flows = []
        seen = set()
        for row in reader:
            if not row:
                continue
            line = reader.line_num
            if len(flows)>=MAX_FLOWS or len(row)!=len(FLOW_COLUMNS):
                raise ValueError(f"第 {line} 列欄位數不符或超過 2,000 筆入出金。")
            reference, stamp, *values = (field.strip() for field in row)
            if not reference or len(reference)>100 or reference in seen or any(not MONEY.fullmatch(value) for value in values):
                raise ValueError(f"第 {line} 列的識別碼或台幣金額無法核對。")
            try:
                when = datetime.fromisoformat(stamp)
                if when.tzinfo is None:
                    raise ValueError("Missing offset")
                when = when.astimezone(TAIPEI)
            except (ValueError, OverflowError):
                raise ValueError(f"第 {line} 列需要含時區的入出金時間。") from None
            amount, before, after = (Decimal(value) for value in values)
            try:
                flow = ExternalFlow(reference, when, amount, before, after)
            except ValueError:
                raise ValueError(f"第 {line} 列估值與入出金金額無法對帳，或轉帳前後已無正資產。")
            flows.append(flow)
            seen.add(reference)
    except (UnicodeError, csv.Error):
        raise ValueError("CSV 無法解碼，請使用 UTF-8 與正確的逗號分隔格式。") from None
    if not flows:
        raise ValueError("CSV 沒有入出金明細。若已確認期間無入出金，請選擇相符的資料選項。")
    return tuple(flows)


def adjusted_performance(series, flows):
    if len(series)<2:
        raise ValueError("請選擇至少兩筆可核對的快照。")
    first_at, previous = series[0]
    last_at, last_value = series[-1]
    if any(value<=0 for _,value in series[:-1]):
        raise ValueError("期初或中間快照的淨值需為正。完整清戶後請分段計算。")
    if last_value<0:
        raise ValueError("末筆資產快照金額不符。")
    snapshots = dict(series)
    events = {}
    for flow in flows:
        if not first_at<flow.occurred_at<last_at:
            raise ValueError("有入出金位於所選期間外或剛好落在端點，請核對期間與入帳順序。")
        if flow.occurred_at in snapshots or flow.occurred_at in events:
            raise ValueError("同一時間有快照或多筆入出金，無法判定入帳先後。請使用可核對的個別時間。")
        events[flow.occurred_at] = flow

    index, peak = Decimal(100), Decimal(100)
    points = [PerformancePoint(first_at,index,Decimal(0))]
    with localcontext() as precision:
        precision.prec = 40
        for when in sorted((snapshots.keys() | events.keys()) - {first_at}):
            flow = events.get(when)
            end = flow.value_before_twd if flow is not None else snapshots[when]
            index = index * end / previous
            peak = max(peak,index)
            points.append(PerformancePoint(when,index,(peak-index)/peak*100))
            previous = flow.value_after_twd if flow is not None else end
    deposits = sum((flow.external_twd for flow in flows if flow.external_twd>0),Decimal(0))
    withdrawals = sum((-flow.external_twd for flow in flows if flow.external_twd<0),Decimal(0))
    return AdjustedPerformance(tuple(points),deposits,withdrawals)
