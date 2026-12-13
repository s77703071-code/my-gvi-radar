"""Run one scheduled worker using a verified TLS connection and its SQL role."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


JOBS = {
    "background": ("gvi_background_worker", ("background_worker", "--limit", "4")),
    "portfolio-risk": ("gvi_portfolio_risk_worker", ("portfolio_risk_worker",)),
    "hedge-grid-watch": ("gvi_hedge_grid_watch_worker", ("hedge_grid_watch_worker",)),
    "radar-watch": ("gvi_radar_watch_worker", ("radar_watch_worker",)),
    "research-ai": ("gvi_research_ai_worker", ("research_ai_worker",)),
    "backtest": ("gvi_backtest_worker", ("backtest_worker",)),
    "edgar-financials": ("gvi_financial_worker", ("edgar_financial_worker",)),
    "taiwan-financials": ("gvi_taiwan_financial_worker", ("taiwan_financial_worker",)),
    "simulation-quotes": ("gvi_background_quote_worker", ("simulation_quote_worker", "--background")),
    "taiwan-closes": ("gvi_market_close_worker", ("taiwan_close_worker",)),
    "us-closes": ("gvi_us_market_close_worker", ("us_close_worker",)),
    "competition-trading-ai": ("gvi_competition_ai_worker", ("competition_ai_worker", "--batch-limit", "3")),
    "competition-pick-ai": (
        "gvi_competition_ai_worker", ("competition_ai_worker", "--stock-picks", "--batch-limit", "3"),
    ),
    "competition-short-closeout": ("gvi_competition_closeout_worker", ("competition_short_closeout_worker",)),
    "competition-short-expenses": (
        "gvi_competition_live_expense_worker", ("competition_short_closeout_worker","--running"),
    ),
    "competition-short-risk": ("gvi_competition_short_risk_worker", ("competition_short_risk_worker",)),
    "competition-short-market": ("gvi_competition_short_market_worker", ("competition_short_market_worker",)),
    "competition-short-compensation": (
        "gvi_competition_short_compensation_worker", ("competition_short_market_worker","--compensation"),
    ),
}
CONNECTION_KEYS = ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGSSLROOTCERT")
IDENTITY = r"""
SELECT current_user AS startup_worker_role \gset
SET ROLE NONE;
SELECT coalesce((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false) AS secure_connection \gset
SET ROLE :"startup_worker_role";
SELECT json_build_object(
    'role', current_user,
    'login', session_user,
    'tls', :'secure_connection' = 't',
    'elevated', EXISTS (
        SELECT FROM pg_roles r
        WHERE r.rolname IN (current_user,session_user)
            AND (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls
                 OR (r.rolname=current_user AND r.rolcanlogin))
    ) OR EXISTS (
        SELECT FROM pg_database d
        WHERE d.datname=current_database() AND pg_has_role(session_user,d.datdba,'MEMBER')
    ),
    'roles', ARRAY(
        SELECT rolname FROM pg_roles
        WHERE rolname<>session_user AND pg_has_role(session_user,oid,'MEMBER')
        ORDER BY rolname
    )
);
"""


def worker_environment(job, config):
    role, args = JOBS[job]
    env = {key: config.get(key, "").strip() for key in CONNECTION_KEYS if key != "PGPASSWORD"}
    env["PGPASSWORD"] = config.get("PGPASSWORD", "")
    login = config.get("GVI_WORKER_LOGIN_ROLE", "")
    if (not all(env.values()) or not re.fullmatch(r"gvi_[a-z][a-z0-9_]{1,48}", login) or login == role
            or not re.fullmatch(r"[a-zA-Z0-9.-]+", env["PGHOST"])
            or env["PGUSER"].split(".", 1)[0] != login
            or not env["PGPORT"].isdigit() or not 1 <= int(env["PGPORT"]) <= 65535
            or not Path(env["PGSSLROOTCERT"]).is_file()):
        raise ValueError("背景工作需要專用登入角色、資料庫連線和憑證。")
    env.update(
        PATH=os.defpath,
        PGSSLMODE="verify-full",
        PGGSSENCMODE="disable",
        PGCONNECT_TIMEOUT="8",
        PGAPPNAME=f"zhengxu-{job}",
        PGOPTIONS=f"-c role={role}",
    )
    if job in ("competition-trading-ai","competition-pick-ai"):
        env["GEMINI_API_KEY"] = config.get("GEMINI_API_KEY", "")
        env["GVI_COMPETITION_GEMINI_MODELS"] = config.get("GVI_COMPETITION_GEMINI_MODELS", "")
        if not all(env[key].strip() for key in ("GEMINI_API_KEY", "GVI_COMPETITION_GEMINI_MODELS")):
            raise ValueError("競賽 AI 尚未設定專用 Gemini 金鑰或核准模型。")
    if job=="competition-trading-ai" and config.get("GVI_COMPETITION_SHORT_AI")=="1":
        env["GVI_COMPETITION_SHORT_AI"] = "1"
    if job=="research-ai":
        for name in ("GVI_BACKGROUND_GEMINI_API_KEY","GVI_BACKGROUND_GEMINI_MODEL"):
            env[name] = config.get(name,"").strip()
            if not env[name]:
                raise ValueError("背景研究尚未設定專用 Gemini 金鑰或核准模型。")
    if job=="edgar-financials":
        from .edgar_financials import CONTACT

        contact = config.get("GVI_EDGAR_CONTACT","").strip()
        if len(contact)>180 or not CONTACT.fullmatch(contact):
            raise ValueError("SEC 財務更新尚未設定服務聯絡信箱。")
        env["GVI_EDGAR_CONTACT"] = contact
    if job == "us-closes":
        from .us_closes import normalize_symbol

        symbols = tuple(dict.fromkeys(normalize_symbol(symbol) for symbol in config.get("GVI_US_CLOSE_SYMBOLS", "").split()))
        env["GVI_MASSIVE_OFFICIAL_CLOSE_KEY"] = config.get("GVI_MASSIVE_OFFICIAL_CLOSE_KEY", "")
        if not env["GVI_MASSIVE_OFFICIAL_CLOSE_KEY"].strip() or not 1 <= len(symbols) <= 10:
            raise ValueError("美股正式收盤工作尚未設定授權與核准標的。")
        args += symbols
    if job == "simulation-quotes" and config.get("GVI_TAIWAN_MARKET_CLOSES") == "1":
        env["GVI_TAIWAN_MARKET_CLOSES"] = "1"
    if job == "simulation-quotes" and config.get("GVI_SIMULATION_SHARED_CLOSES") == "1":
        env["GVI_SIMULATION_SHARED_CLOSES"] = "1"
    if job == "taiwan-closes" and config.get("GVI_COMPETITION_TAIWAN_CLOSE_SYNC") == "1":
        env["GVI_COMPETITION_TAIWAN_CLOSE_SYNC"] = "1"
    if job in ("portfolio-risk", "radar-watch", "research-ai", "edgar-financials", "taiwan-financials", "backtest") and config.get("GVI_WORKER_TELEMETRY")=="1":
        env["GVI_WORKER_TELEMETRY"] = "1"
    return role, login, args, env


def verify_connection(env, role, login, run=subprocess.run):
    result = run(
        ["psql", "--no-psqlrc", "--no-password", "--quiet", "--tuples-only", "--no-align",
         "-v", "ON_ERROR_STOP=1"],
        input="SET statement_timeout='6s';\n" + IDENTITY,
        text=True, check=True, capture_output=True, env=env, timeout=16,
    )
    if json.loads(result.stdout) != {"role": role, "login": login, "tls": True, "elevated": False, "roles": [role]}:
        raise ValueError("資料庫未確認 TLS、專用登入或預期的最小權限角色。")


def main():
    parser = argparse.ArgumentParser(description="核對身份後啟動單一正序背景工作。")
    parser.add_argument("job", choices=JOBS)
    parser.add_argument("--verify", action="store_true", help="僅核對 TLS 與工作角色，不領取工作。")
    args = parser.parse_args()
    try:
        role, login, command, env = worker_environment(args.job, os.environ)
        verify_connection(env, role, login)
        if args.verify:
            print("背景工作 TLS 與專用角色核對通過。")
            return 0
        return subprocess.run([sys.executable, "-E", "-m", "zhengxu." + command[0], *command[1:]],
                              env=env, check=False, timeout=420).returncode
    except (OSError, ValueError, subprocess.SubprocessError):
        print("背景工作未通過連線或執行核對，請查看服務設定及異常時間。")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
