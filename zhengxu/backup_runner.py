"""Create one encrypted PostgreSQL snapshot without staging a plaintext file."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4


SCHEMA_NAME = re.compile(r"[a-z][a-z0-9_]{0,62}")
RECIPIENT_FINGERPRINT = re.compile(r"(?:[A-F0-9]{40}|[A-F0-9]{64})")
AUTH_TABLES = frozenset(("users", "identities"))
AUTH_MIGRATION_TABLES = frozenset(("schema_migrations",))
SNAPSHOT_TOKEN = re.compile(r"[0-9A-Fa-f]+-[0-9A-Fa-f]+-[0-9]+")
END_MARKER = "zhengxu_backup_catalog_end"
CONNECTIVITY_KEYS = ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGSSLROOTCERT", "PGPASSFILE")
CATALOG_SQL = """
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT current_database(), current_user;
SELECT pg_export_snapshot();
SELECT nspname FROM pg_namespace
WHERE nspname IN ('public','auth') OR left(nspname, 4) = 'gvi_'
ORDER BY nspname;
SELECT '|' AS list_separator;
SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='auth' AND c.relkind IN ('r','p','m','f')
ORDER BY c.relname;
"""


@dataclass(frozen=True)
class BackupSettings:
    label: str
    destination: Path
    keyring: Path
    recipient: str
    connection: dict[str, str]

    @classmethod
    def from_environment(cls, env):
        label = env.get("GVI_BACKUP_LABEL", "")
        recipient = env.get("GVI_BACKUP_GPG_RECIPIENT", "").upper()
        if not SCHEMA_NAME.fullmatch(label) or not RECIPIENT_FINGERPRINT.fullmatch(recipient):
            raise ValueError("Backup label or public key fingerprint is missing or invalid")
        destination = Path(env["GVI_BACKUP_REPOSITORY"])
        keyring = Path(env["GVI_BACKUP_GPG_HOME"])
        for folder in (destination, keyring):
            if not folder.is_absolute() or not folder.is_dir():
                raise ValueError("Backup and keyring directories must be absolute existing paths")
            if os.name == "posix" and stat.S_IMODE(folder.stat().st_mode) & 0o077:
                raise ValueError("Backup and keyring directories must be private")
        connection = {key: env[key] for key in CONNECTIVITY_KEYS if env.get(key)}
        if env.get("CREDENTIALS_DIRECTORY"):
            directory = Path(env["CREDENTIALS_DIRECTORY"])
            connection.update(PGSSLROOTCERT=str(directory / "backup-ca"),
                              PGPASSFILE=str(directory / "backup-pgpass"))
        if set(connection) != set(CONNECTIVITY_KEYS) or not connection["PGPORT"].isdigit():
            raise ValueError("Explicit PostgreSQL host, port, database, user, certificate and password file are required")
        for key in ("PGSSLROOTCERT", "PGPASSFILE"):
            file = Path(connection[key])
            if not file.is_absolute() or not file.is_file():
                raise ValueError("PostgreSQL certificate and password files must be available")
        if os.name == "posix" and stat.S_IMODE(Path(connection["PGPASSFILE"]).stat().st_mode) & 0o077:
            raise ValueError("The PostgreSQL password file must be private")
        connection.update(PGSSLMODE="verify-full", PGCONNECT_TIMEOUT="15")
        return cls(label, destination, keyring, recipient, connection)


@contextmanager
def database_snapshot(config, psql_command):
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env.update(config.connection)
    with subprocess.Popen(
        [*psql_command, "-XqwAt", "-v", "ON_ERROR_STOP=1", "-F", "|"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", env=env,
    ) as source:
        try:
            source.stdin.write(CATALOG_SQL + f"SELECT '{END_MARKER}';\n")
            source.stdin.flush()
            parsed = []
            for line in source.stdout:
                value = line.strip()
                if value == END_MARKER:
                    break
                parsed.append(value)
            else:
                raise RuntimeError("Could not establish a consistent database snapshot")

            if not parsed or parsed[0] != f"{config.connection['PGDATABASE']}|{config.connection['PGUSER']}":
                raise ValueError("Connected database or role does not match the backup configuration")
            if len(parsed) < 3 or not SNAPSHOT_TOKEN.fullmatch(parsed[1]):
                raise RuntimeError("PostgreSQL did not return a snapshot identifier")
            split = parsed.index("|", 2)
            schemas, auth = parsed[2:split], parsed[split + 1:]
            if not {"public", "auth"} <= set(schemas) or not AUTH_TABLES <= set(auth):
                raise ValueError("Required application or Auth relations are missing")
            if any(not SCHEMA_NAME.fullmatch(name) for name in schemas + auth):
                raise ValueError("An unexpected schema or relation name requires backup review")
            yield env, parsed[1], schemas, auth
        finally:
            source.stdin.close()
            source.wait(timeout=20)


def create_backup(config, *, psql_command=("psql",), dump_command=("pg_dump",), gpg_command=("gpg",)):
    begin = datetime.now(timezone.utc)
    backup_name = f"{config.label}-{begin:%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}"
    keyring_options = [*gpg_command, "--no-options", "--batch", "--no-tty", "--homedir", str(config.keyring)]
    with database_snapshot(config, psql_command) as (db_env, snapshot, schemas, auth):
        auth_data = AUTH_TABLES | (AUTH_MIGRATION_TABLES & set(auth))
        with TemporaryDirectory(dir=config.destination, prefix=".preparing-") as temporary:
            folder = Path(temporary)
            archive = folder / "database.dump.gpg"
            arguments = [*dump_command, "--no-password", "--format=custom", "--strict-names",
                         "--lock-wait-timeout=8s", f"--snapshot={snapshot}", *(f"--schema={name}" for name in schemas),
                         *(f"--exclude-table-data-and-children=auth.{name}" for name in auth if name not in auth_data)]
            with subprocess.Popen(arguments, env=db_env, stdout=subprocess.PIPE) as dump:
                with subprocess.Popen(
                    [*keyring_options, "--trust-model", "always", "--recipient", config.recipient,
                     "--output", str(archive), "--encrypt"],
                    stdin=dump.stdout,
                ) as encryption:
                    dump.stdout.close()
                    encryption_result = encryption.wait()
                    dump_result = dump.wait()
            if dump_result != 0 or encryption_result != 0 or not archive.is_file() or archive.stat().st_size == 0:
                raise RuntimeError("Backup stream or encryption failed")
            with archive.open("rb+") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
                os.fsync(stream.fileno())
            manifest = {
                "format": "zhengxu-encrypted-postgres-backup", "schema_version": 1,
                "started_at_utc": begin.isoformat(), "finished_at_utc": datetime.now(timezone.utc).isoformat(),
                "environment": config.label, "schemas": schemas, "auth_data_tables": sorted(auth_data),
                "recipient_fingerprint": config.recipient, "file": archive.name,
                "size_bytes": archive.stat().st_size, "encrypted_sha256": digest, "restore_verified": False,
            }
            with (folder / "manifest.json").open("w", encoding="utf-8") as stream:
                stream.write(json.dumps(manifest, indent=2) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            published = config.destination / backup_name
            folder.rename(published)
            if os.name == "posix":
                directory = os.open(config.destination, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
    return published


def main():
    os.umask(0o077)
    try:
        path = create_backup(BackupSettings.from_environment(os.environ))
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        raise SystemExit("Backup did not complete. Check the connection, disk space, and encryption configuration.")
    print(f"Encrypted snapshot published at {path}. Offline restore verification remains required.", flush=True)


if __name__ == "__main__":
    main()
