"""Capture and recheck exact cash-adjusted performance inputs on the same ledger."""

import csv
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from io import StringIO
import json

from .asset_state import ledger_number
from .portfolio_performance import (
    FLOW_COLUMNS, MAX_FLOWS, METHOD_VERSION, AdjustedPerformance, adjusted_performance, read_external_flows,
)
from .portfolio_risk import DRAWDOWN_KEYS, drawdown_status, observed_snapshot_values


FORMAT = "zhengxu-portfolio-adjusted-performance"
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class PerformanceEvidence:
    result: AdjustedPerformance
    snapshots: int
    flows: int
    digest: str
    thresholds: dict


def _encode(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode("utf-8")


def _scope_key(scope):
    return sha256(scope.encode("utf-8")).hexdigest()


def _record(result, thresholds):
    return {
        "deposits_twd": str(result.deposits_twd),
        "withdrawals_twd": str(result.withdrawals_twd),
        "total_return_pct": str(result.total_return_pct),
        "deepest_drawdown_pct": str(result.deepest_drawdown_pct),
        "risk_status": drawdown_status(result.points[-1].drawdown_pct, thresholds),
        "points": [{"observed_at":point.observed_at.isoformat(),"normalized_value":str(point.normalized_value),
                    "drawdown_pct":str(point.drawdown_pct)} for point in result.points],
    }


def capture_adjusted_performance(scope, series, flows, result, settings):
    thresholds = {
        field: str(value) if value is not None else None
        for field,value in ((field,ledger_number(settings.get(field))) for field in DRAWDOWN_KEYS)
    }
    inputs = {
        "method": METHOD_VERSION,
        "ledger": _scope_key(scope),
        "flow_coverage": "complete_records" if flows else "no_external_flows",
        "thresholds": thresholds,
        "snapshots": [{"snapshot_date":stamp.isoformat(),"total_value_twd":str(value)} for stamp,value in series],
        "flows": [{"reference":flow.reference,"occurred_at":flow.occurred_at.isoformat(),
                   "external_twd":str(flow.external_twd),"value_before_twd":str(flow.value_before_twd),
                   "value_after_twd":str(flow.value_after_twd)} for flow in sorted(flows,key=lambda item:item.occurred_at)],
    }
    fingerprint = sha256(_encode(inputs)).hexdigest()
    document = {"format":FORMAT,"schema":1,"input":inputs,"input_sha256":fingerprint,
                "result":_record(result,thresholds)}
    data = _encode(document)
    if len(data)>MAX_ARCHIVE_BYTES:
        raise ValueError("績效證據超過下載上限，請縮短核對期間。")
    return data,fingerprint


def _read_flow_records(coverage, rows):
    if coverage=="no_external_flows" and rows==[]:
        return ()
    if coverage!="complete_records" or not isinstance(rows,list) or not 1<=len(rows)<=MAX_FLOWS:
        raise ValueError("檔案中的外部資金資料無法核對。")
    csv_data = StringIO(newline="")
    writer = csv.DictWriter(csv_data,fieldnames=FLOW_COLUMNS)
    writer.writeheader()
    for row in rows:
        if (not isinstance(row,dict) or set(row)!=set(FLOW_COLUMNS)
                or not all(isinstance(value,str) for value in row.values())):
            raise ValueError("檔案中的外部資金欄位無法核對。")
        writer.writerow(row)
    return read_external_flows(csv_data.getvalue().encode("utf-8"))


def verify_adjusted_performance(data, scope, available):
    if not data or len(data)>MAX_ARCHIVE_BYTES:
        raise ValueError("請提供 2 MB 以內的績效證據 JSON。")
    try:
        document = json.loads(data)
        if not isinstance(document,dict) or document.get("format")!=FORMAT or document.get("schema")!=1:
            raise ValueError("績效證據格式無法核對。")
        inputs = document["input"]
        if not isinstance(inputs,dict) or inputs.get("method")!=METHOD_VERSION:
            raise ValueError("目前無法重跑此績效計算版本。")
        if inputs.get("ledger")!=_scope_key(scope):
            raise ValueError("請使用這本投資組合原先下載的績效證據。")
        fingerprint = sha256(_encode(inputs)).hexdigest()
        if document.get("input_sha256")!=fingerprint:
            raise ValueError("績效證據的來源指紋不一致。")
        records = inputs["snapshots"]
        if not isinstance(records,list) or not all(isinstance(row,dict) for row in records):
            raise ValueError("績效證據缺少快照資料。")
        original = observed_snapshot_values(records)
        if (len(original)<2 or original[-1][0]>datetime.now(original[-1][0].tzinfo)
                or tuple(item for item in available if original[0][0]<=item[0]<=original[-1][0])!=original):
            raise ValueError("本帳本的選定快照有差異，請重新計算此期間。")
        flows = _read_flow_records(inputs["flow_coverage"],inputs["flows"])
        result = adjusted_performance(original,flows)
        thresholds = inputs["thresholds"]
        if (not isinstance(thresholds,dict) or set(thresholds)!=set(DRAWDOWN_KEYS)
                or any(value is not None and (not isinstance(value,str) or ledger_number(value) is None)
                       for value in thresholds.values())):
            raise ValueError("原績效的風控門檻無法核對。")
        if document.get("result")!=_record(result,thresholds):
            raise ValueError("重跑後的績效結果與證據檔有差異。")
    except (KeyError,TypeError,UnicodeError,OverflowError,RecursionError) as error:
        raise ValueError("績效證據的欄位或數值無法核對。") from error
    return PerformanceEvidence(result,len(original),len(flows),fingerprint,thresholds)
