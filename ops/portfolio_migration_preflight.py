"""Offline reconciliation of existing v1 portfolio exports. Never writes a ledger."""

import argparse
from collections import defaultdict
import hashlib
import json
from decimal import Decimal
from pathlib import Path


def _group(rows, keys):
    grouped = defaultdict(list)
    for row in rows:
        identity = tuple(row[key] for key in keys)
        if not all(isinstance(item, str) and item.strip() for item in identity):
            raise ValueError("Invalid row identity")
        grouped[identity].append(row)
    return grouped


def _compare(legacy, cloud, keys):
    left, right = _group(legacy, keys), _group(cloud, keys)
    output = {"legacy_only": 0, "cloud_only": 0, "matched": 0, "conflict": 0, "ambiguous": 0}
    for key in left.keys() | right.keys():
        a, b = left.get(key, []), right.get(key, [])
        if max(len(a), len(b)) > 1:
            name = "ambiguous"
        elif not a:
            name = "cloud_only"
        elif not b:
            name = "legacy_only"
        else:
            name = "matched" if a == b else "conflict"
        output[name] += 1
    return output


def compare_exports(legacy, cloud):
    for candidate in (legacy, cloud):
        if (not isinstance(candidate, dict) or candidate.get("schema_version") != 1
                or not isinstance(candidate.get("settings"), dict)
                or not all(isinstance(candidate.get(key), list) for key in ("positions", "snapshots"))):
            raise ValueError("Expected the app's version 1 portfolio export")
    position_counts = _compare(legacy["positions"], cloud["positions"], ("symbol", "asset_type", "currency"))
    snapshot_counts = _compare(legacy["snapshots"], cloud["snapshots"], ("snapshot_date",))
    setting_counts = _compare(
        [{"key": key, "value": value} for key, value in legacy["settings"].items()],
        [{"key": key, "value": value} for key, value in cloud["settings"].items()],
        ("key",),
    )
    return {
        "status": "manual_review_required",
        "positions": position_counts, "snapshots": snapshot_counts, "settings": setting_counts,
        "ownership_verified": False, "ledger_changed": False,
        "scope": "holdings/settings/snapshots only; source exports do not establish ownership or cover transactions/income",
    }


def _read(path):
    content = Path(path).read_bytes()
    def reject_nonfinite(value):
        raise ValueError("Nonfinite value in export")
    return json.loads(content, parse_float=Decimal, parse_constant=reject_nonfinite), hashlib.sha256(content).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("legacy_export")
    parser.add_argument("cloud_export")
    args = parser.parse_args()
    try:
        legacy, legacy_hash = _read(args.legacy_export)
        cloud, cloud_hash = _read(args.cloud_export)
        summary = compare_exports(legacy, cloud)
    except (OSError, KeyError, TypeError, ValueError):
        parser.error("無法核對匯出格式或必要欄位；未寫入任何資料。")
    summary["legacy_sha256"] = legacy_hash
    summary["cloud_sha256"] = cloud_hash
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
