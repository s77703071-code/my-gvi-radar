"""Prepare a sanitized SQLite replacement from an authorized offline snapshot."""

import argparse
from contextlib import closing
from hashlib import file_digest
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
from tempfile import TemporaryDirectory
from uuid import UUID

from .accounts import _stable_local_user_id


OWNER_COLUMNS = {
    "portfolio_positions": "user_id",
    "portfolio_snapshots": "user_id",
    "portfolio_user_settings": "user_id",
    "account_email_challenges": "user_id",
    "app_users": "id",
}
KNOWN_SHARED_TABLES = {
    "market_data", "chip_flow_observations", "institutional_top10_appearances",
    "institutional_top10_snapshot_days", "portfolio_settings", "official_closes",
}
SIDECARS = ("-wal", "-shm", "-journal")


def _sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _sidecars(path):
    return any(Path(str(path) + suffix).exists() for suffix in SIDECARS)


def _verify_schema(db):
    tables = dict(db.execute("SELECT name, sql FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
    if set(OWNER_COLUMNS) - tables.keys() or tables.keys() - OWNER_COLUMNS.keys() - KNOWN_SHARED_TABLES:
        raise ValueError("SQLite schema has missing or unreviewed tables")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE type IN ('trigger','view') LIMIT 1").fetchone():
        raise ValueError("SQLite schema contains unreviewed triggers or views")
    for table, column in OWNER_COLUMNS.items():
        if column not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
            raise ValueError("SQLite account ownership columns do not match")
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite snapshot failed its integrity check")


def _remove_owned_rows(db, owner, email):
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA secure_delete=ON")
    db.execute("BEGIN IMMEDIATE")
    _verify_schema(db)
    row = db.execute("SELECT email FROM app_users WHERE id=?", (owner,)).fetchone()
    counts = {table: db.execute(f"SELECT count(*) FROM {table} WHERE {column}=?", (owner,)).fetchone()[0]
              for table, column in OWNER_COLUMNS.items()}
    if row is None:
        if any(counts.values()):
            raise ValueError("A matching account row is required to attribute existing SQLite records")
        return counts
    if not isinstance(row[0], str) or row[0].strip().casefold() != email:
        raise ValueError("The verified Auth email does not match the SQLite account")
    for table, column in OWNER_COLUMNS.items():
        cursor = db.execute(f"DELETE FROM {table} WHERE {column}=?", (owner,))
        if cursor.rowcount != counts[table]:
            raise RuntimeError("SQLite deletion did not match the original row counts")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("SQLite deletion would leave a foreign key violation")
    return counts


def prepare_local_erasure(source, destination, *, account_id, verified_email, source_sha256):
    """Make a new compact database and leave the offline input unchanged."""
    source, destination = Path(source).absolute(), Path(destination).absolute()
    if source.is_symlink() or not source.is_file() or _sidecars(source):
        raise ValueError("Use a closed SQLite snapshot with no journal files")
    if destination.exists() or destination.is_symlink() or not destination.parent.is_dir() or _sidecars(destination):
        raise ValueError("Choose an unused output path in a private working directory")
    if os.name == "posix" and stat.S_IMODE(destination.parent.stat().st_mode) & 0o077:
        raise ValueError("The output directory must be private")
    if not isinstance(source_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", source_sha256):
        raise ValueError("Provide the reviewed SHA-256 of the offline SQLite snapshot")
    if not hmac.compare_digest(_sha256(source), source_sha256):
        raise ValueError("SQLite snapshot digest differs from the reviewed copy")
    try:
        owner = _stable_local_user_id(str(UUID(account_id)))
    except (TypeError, AttributeError, ValueError) as error:
        raise ValueError("A verified Supabase account ID is required") from error
    if not isinstance(verified_email, str) or not verified_email.strip() or owner <= 0:
        raise ValueError("A verified Supabase account email is required")
    email = verified_email.strip().casefold()

    with TemporaryDirectory(prefix=".sqlite-erasure-", dir=destination.parent) as temporary:
        work = Path(temporary) / "working.db"
        compact = Path(temporary) / "sanitized.db"
        uri = source.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as original, closing(sqlite3.connect(work)) as db:
            original.backup(db)
            with db:
                counts = _remove_owned_rows(db, owner, email)
            db.execute("VACUUM INTO ?", (str(compact),))
        with closing(sqlite3.connect(compact)) as inspected:
            _verify_schema(inspected)
            if any(inspected.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (owner,)).fetchone()
                   for table, column in OWNER_COLUMNS.items()):
                raise RuntimeError("Sanitized copy still contains owned rows")
        if _sidecars(source) or not hmac.compare_digest(_sha256(source), source_sha256):
            raise ValueError("The approved SQLite snapshot changed during preparation")
        with compact.open("rb+") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
            os.fsync(stream.fileno())
        if os.name == "nt":
            compact.rename(destination)
        else:
            os.link(compact, destination)
    return {"source_sha256": source_sha256, "sanitized_sha256": digest, "removed_rows": counts}


def main():
    cli = argparse.ArgumentParser(description="Prepare a sanitized copy of a reviewed SQLite snapshot.")
    cli.add_argument("source", type=Path)
    cli.add_argument("destination", type=Path)
    options = cli.parse_args()
    os.umask(0o077)
    try:
        case = json.load(sys.stdin)
        if not isinstance(case, dict) or set(case) != {"account_id", "verified_email", "source_sha256"}:
            raise ValueError("Provide the case identity and approved SHA-256 through standard input")
        receipt = prepare_local_erasure(options.source, options.destination, **case)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        raise SystemExit(f"SQLite copy preparation stopped. {error}") from None
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
