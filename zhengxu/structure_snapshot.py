"""Export and rehydrate one structure data snapshot with its manual events."""

from hashlib import sha256
import json

from .radar_daily import radar_reference
from .research_strategy_evidence import json_bytes
from .structure_bars import restore_structure_bars
from .structure_events import record_manual_structure


SCHEMA = 1
MAX_BYTES = 1_500_000


def encode_structure_snapshot(symbol,zone,source,evidence,events):
    snapshot = {
        "schema":SCHEMA,"symbol":symbol,"zone":zone,"provider":source,
        "observed_at":evidence.observed_at.isoformat(),"source":evidence.source_record,
        "source_sha256":evidence.source_sha256,
        "events":[event.record() for event in events if event.input_sha256==evidence.source_sha256],
    }
    encoded = json_bytes({**snapshot,"sha256":sha256(json_bytes(snapshot)).hexdigest()})
    if len(encoded)>MAX_BYTES:
        raise ValueError("快照超出可匯入的檔案大小。")
    return encoded


def decode_structure_snapshot(content,symbol,interval):
    if len(content)>MAX_BYTES:
        raise ValueError("結構快照須小於 1.5 MB。")
    try:
        snapshot = json.loads(content)
        if not isinstance(snapshot,dict):
            raise ValueError("無法辨識結構快照。")
        digest = snapshot.pop("sha256",None)
        if digest!=sha256(json_bytes(snapshot)).hexdigest() or snapshot.get("schema")!=SCHEMA:
            raise ValueError("快照指紋或版本不符。")
        _,_,zone = radar_reference(symbol)
        if snapshot["symbol"]!=symbol or snapshot["zone"]!=zone:
            raise ValueError("請先切換到快照的股票代碼。")
        evidence = restore_structure_bars(snapshot["source"],snapshot["observed_at"])
        if evidence.interval!=interval:
            raise ValueError("請先選擇快照中的研究 K 線週期。")
        provider = snapshot["provider"]
        rows = snapshot["events"]
        if (evidence.source_sha256!=snapshot["source_sha256"] or not isinstance(provider,str)
                or not provider.strip() or len(provider)>800 or not isinstance(rows,list) or len(rows)>1500):
            raise ValueError("快照的行情來源或結構事件無法核對。")
        events = []
        for row in rows:
            event = record_manual_structure(symbol,evidence,kind=row["kind"],ma_level=row["ma_level"],
                                            start=row["anchor_start"],end=row["anchor_end"],
                                            start_price=row["start_price"],end_price=row["end_price"],
                                            recorded_at=row["recorded_at"])
            if event.record()!=row:
                raise ValueError("備份內的結構事件與資料指紋不符。")
            events.append(event)
    except (KeyError,TypeError,ArithmeticError,RecursionError,UnicodeError) as error:
        raise ValueError("無法辨識結構快照。") from error
    except json.JSONDecodeError as error:
        raise ValueError("請選擇有效的 JSON 快照。") from error
    return evidence,zone,provider,tuple(events)
