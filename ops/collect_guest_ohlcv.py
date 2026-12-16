"""Collect one disclosed TWSE open-data day into the persistent guest archive.

This operator command does not run from a guest session. It uses one fixed source,
does not send credentials, and never replaces an existing dated file.
"""
import argparse
from dataclasses import dataclass
from datetime import datetime, time
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

import numpy as np

from zhengxu.guest_prices import archive_directory, fetch_open_data, parse_open_data
from zhengxu.guest_research import POOL

_TAIPEI = ZoneInfo("Asia/Taipei")
_CODES = tuple(symbol[:-3] for symbol in POOL)
_MAX_BYTES = 500_000


@dataclass(frozen=True)
class Evidence:
    outcome: str
    day: str
    digest: str


def _complete_market_rows(table):
    if set(table.index) != set(_CODES):
        return False
    numeric = table[["Open","High","Low","Close","Volume"]].to_numpy(dtype=float)
    if not np.isfinite(numeric).all():
        return False
    for opening,high,low,close,volume in numeric:
        if not (0 < low <= min(opening,close) <= max(opening,close) <= high and volume >= 0):
            return False
    return True


def archive_bytes(directory, payload, *, now):
    day, rows = parse_open_data(payload, _CODES)
    instant = now.astimezone(_TAIPEI)
    if day > instant.date():
        raise ValueError("來源交易日在未來。")
    if day == instant.date() and instant.time() < time(13,40):
        raise ValueError("台北時間尚未到盤後收錄時段。")
    if not _complete_market_rows(rows):
        raise ValueError("核對的四檔資料不完整，不存入回測歷史。")
    saved_dir = Path(directory)
    if not saved_dir.is_absolute() or not saved_dir.is_dir() or saved_dir.is_symlink():
        raise ValueError("封存目錄須為既有絕對路徑，且不能是符號連結。")
    target = saved_dir / (day.isoformat() + ".csv")
    fingerprint = sha256(payload).hexdigest()
    scratch = None
    try:
        with NamedTemporaryFile(dir=saved_dir,prefix=".guest-snapshot-",delete=False) as handle:
            scratch=Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        # Atomic publication without replacing a simultaneously installed archive.
        try:
            os.link(scratch,target,follow_symlinks=False)
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or target.stat().st_size > _MAX_BYTES:
                raise ValueError("同日封存不是可核對的一般檔案。") from None
            if sha256(target.read_bytes()).hexdigest() != fingerprint:
                raise ValueError("同日來源內容有改動；保留舊檔，需人工核對更正。") from None
            return Evidence("already-current",day.isoformat(),fingerprint)
        return Evidence("archived",day.isoformat(),fingerprint)
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir",type=Path,help="Existing persistent directory shared with guest reader")
    args=parser.parse_args()
    try:
        directory=args.archive_dir if args.archive_dir is not None else archive_directory(require_config=True)
        proof=archive_bytes(directory,fetch_open_data(),now=datetime.now(_TAIPEI))
    except (OSError,ValueError) as error:
        # No upstream raw exception, URL, or machine path in the public operator report.
        print(f"未封存：{str(error) if isinstance(error,ValueError) else '下載或封存目錄暫時不可用。'}",file=sys.stderr)
        return 1
    print(f"{proof.outcome} | {proof.day} | sha256:{proof.digest}")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
