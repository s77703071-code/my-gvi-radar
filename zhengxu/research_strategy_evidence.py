"""Record the exact normalized inputs and rerun a known strategy engine version."""

import hashlib
import json
import re

import numpy as np
import pandas as pd

from .backtest import STRATEGY_COLUMNS, STRATEGY_ENGINE_VERSION, run_ai_candidate_backtests


ARCHIVE_SCHEMA = 1
MAX_BARS = 2000
MIN_BARS = 504
NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
MARKET_OPTIONS = {"台股普通股": True, "美股普通股": False}


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(inputs):
    return hashlib.sha256(json_bytes(inputs)).hexdigest()


def _result(result):
    metrics = [
        {key: (str(value) if np.isfinite(value) else None) if isinstance(value, float) else value
         for key, value in row.items()}
        for row in result["table"].to_dict(orient="records")
    ]
    return {
        **{key: result[key] for key in ("best", "selected_candidate", "period", "assumptions")},
        "metrics": metrics,
    }


def capture_strategy_evidence(result, symbol, market, quote):
    frame = result["input_frame"]
    if len(frame)>MAX_BARS:
        raise ValueError("日線筆數超出研究證據上限。")
    inputs = {
        "engine": STRATEGY_ENGINE_VERSION,
        "market": market,
        "symbol": symbol,
        "bars": [[row[0].isoformat(), *(str(value) for value in row[1:])]
                 for row in frame.itertuples(name=None)],
    }
    return {
        "schema": ARCHIVE_SCHEMA,
        "input": inputs,
        "input_digest": _digest(inputs),
        "source": quote.source,
        "source_status": quote.status.value,
        "retrieved_at": quote.retrieved_at.isoformat() if quote.retrieved_at else None,
        "quote_as_of": quote.as_of.isoformat() if quote.as_of else None,
        "runtime": {"numpy": np.__version__, "pandas": pd.__version__},
        "result": _result(result),
    }


def restore_strategy_input(archive, symbol):
    if not isinstance(archive, dict) or archive.get("schema") != ARCHIVE_SCHEMA:
        raise ValueError("目前無法辨識保存的研究證據格式。")
    data = archive.get("input")
    if (not isinstance(data, dict) or data.get("market") not in MARKET_OPTIONS or data.get("symbol") != symbol
            or not isinstance(data.get("bars"), list) or not MIN_BARS <= len(data["bars"]) <= MAX_BARS
            or archive.get("input_digest") != _digest(data)):
        raise ValueError("研究證據與當時的日線指紋不符。")
    if data.get("engine") != STRATEGY_ENGINE_VERSION:
        raise ValueError("目前無法執行這個歷史策略版本，仍可查看原存檔。")
    dates, values = [], []
    for row in data["bars"]:
        if (not isinstance(row, list) or len(row) != 6 or not isinstance(row[0], str) or len(row[0])>35
                or any(not isinstance(value,str) or len(value)>32 or not NUMBER.fullmatch(value) for value in row[1:])):
            raise ValueError("保存的日線欄位或精度不符。")
        dates.append(pd.Timestamp(row[0]))
        values.append([int(value) if re.fullmatch(r"[+-]?[0-9]+", value) else float(value) for value in row[1:]])
    index = pd.DatetimeIndex(dates)
    frame = pd.DataFrame(values, index=index, columns=STRATEGY_COLUMNS)
    if (index.hasnans or index.tz is not None or not index.is_monotonic_increasing
            or index.normalize().has_duplicates or not np.isfinite(frame.to_numpy(dtype=float)).all()
            or (frame["Close"] <= 0).any()):
        raise ValueError("保存的日線時間或數值不符。")
    return frame, MARKET_OPTIONS[data["market"]]


def verify_saved_strategy(archive, symbol):
    frame, taiwan = restore_strategy_input(archive, symbol)
    return _result(run_ai_candidate_backtests(frame, taiwan)) == archive.get("result")
