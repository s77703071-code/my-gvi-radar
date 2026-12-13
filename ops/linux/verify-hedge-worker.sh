#!/usr/bin/env bash
set -euo pipefail

pg_bin="$(pg_config --bindir)"
fixture="$(mktemp -d)"
readonly fixture
trap '"$pg_bin/pg_ctl" -D "$fixture/db" -m immediate -w stop >/dev/null 2>&1 || true
      rm -rf -- "$fixture"' EXIT

openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
    -addext 'subjectAltName=DNS:localhost' \
    -keyout "$fixture/server.key" -out "$fixture/server.crt" 2>"$fixture/openssl.log"
chmod 600 "$fixture/server.key"

"$pg_bin/initdb" -D "$fixture/db" --auth-local=trust --auth-host=scram-sha-256 \
    --encoding=UTF8 --locale=C >/dev/null
"$pg_bin/pg_ctl" -D "$fixture/db" -l "$fixture/postgres.log" -w start \
    -o "-h 127.0.0.1 -p 54328 -k $fixture -c ssl=on -c ssl_cert_file=$fixture/server.crt -c ssl_key_file=$fixture/server.key"

fixture_password="$(openssl rand -hex 24)"
psql -X --no-password -h "$fixture" -p 54328 -d postgres -v ON_ERROR_STOP=1 \
    -v "fixture_password=$fixture_password" -q <<'SQL'
CREATE ROLE gvi_hedge_grid_watch_worker NOLOGIN;
CREATE ROLE gvi_fixture_hedge_watch LOGIN NOINHERIT PASSWORD :'fixture_password';
GRANT gvi_hedge_grid_watch_worker TO gvi_fixture_hedge_watch;
CREATE SCHEMA gvi_hedge_grid_watch_private;
CREATE FUNCTION gvi_hedge_grid_watch_private.claim() RETURNS jsonb
    LANGUAGE sql AS 'SELECT NULL::jsonb';
REVOKE ALL ON FUNCTION gvi_hedge_grid_watch_private.claim() FROM PUBLIC;
GRANT USAGE ON SCHEMA gvi_hedge_grid_watch_private TO gvi_hedge_grid_watch_worker;
GRANT EXECUTE ON FUNCTION gvi_hedge_grid_watch_private.claim() TO gvi_hedge_grid_watch_worker;
SQL

export PGHOST=localhost PGPORT=54328 PGDATABASE=postgres PGUSER=gvi_fixture_hedge_watch
export GVI_WORKER_LOGIN_ROLE=gvi_fixture_hedge_watch
export PGSSLROOTCERT="$fixture/server.crt" PGPASSWORD="$fixture_password"
python -m zhengxu.worker_launcher hedge-grid-watch --verify
result="$(python -m zhengxu.worker_launcher hedge-grid-watch)"
printf '%s\n' "$result"
[[ "$result" == "對沖網格風險巡檢狀態 idle" ]]
printf '%s\n' 'PASS restricted TLS worker started and exited while idle.'
