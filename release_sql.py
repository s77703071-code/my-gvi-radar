"""Build one transaction from the candidate's reviewed SQL files."""

import argparse
from dataclasses import dataclass
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent / "sql"
INSTALL = (
    "simulation_ledger_install.sql",
    "research_journal_install.sql",
    "research_strategy_archive_install.sql",
    "replay_journal_install.sql",
    "competition_install.sql",
    "competition_admin_install.sql",
    "platform_access_install.sql",
    "market_closes_install.sql",
    "competition_roster_admin_install.sql",
    "competition_ai_install.sql",
    "competition_pick_ai_install.sql",
    "trade_journal_install.sql",
    "competition_scoring_install.sql",
    "competition_recap_install.sql",
    "member_benefits_install.sql",
    "competition_rewards_install.sql",
    "member_store_install.sql",
    "education_install.sql",
    "education_seed_v1.sql",
    "community_install.sql",
    "notifications_install.sql",
    "background_install.sql",
    "monitoring_install.sql",
)
PAUSE = (
    "simulation_shared_close_pause.sql",
    "competition_taiwan_close_sync_pause.sql",
    "competition_short_ai_pause.sql",
    "competition_short_recap_pause.sql",
    "competition_short_journal_pause.sql",
    "competition_short_fee_portal_pause.sql",
    "competition_short_dividend_portal_pause.sql",
    "competition_short_cover_payment_pause.sql",
    "hedge_grid_watch_pause.sql",
    "competition_short_portal_pause.sql",
    "competition_short_policy_pause.sql",
    "account_watchlist_pause.sql",
    "account_research_notes_pause.sql",
    "account_deletion_request_pause.sql",
    "account_session_guard_pause.sql",
    "member_account_export_pause.sql",
    "trade_account_export_pause.sql",
    "competition_short_account_export_pause.sql",
    "community_account_export_pause.sql",
    "research_jobs_account_export_pause.sql",
    "radar_watch_pause.sql",
    "portfolio_risk_watch_pause.sql",
    "research_ai_jobs_pause.sql",
    "worker_telemetry_pause.sql",
    "edgar_financials_pause.sql",
    "taiwan_financials_pause.sql",
    "backtest_jobs_pause.sql",
    "research_strategy_archive_pause.sql",
    "hedge_grid_archive_pause.sql",
    "us_market_closes_pause.sql",
    "market_closes_pause.sql",
    "platform_access_pause.sql",
    "monitoring_pause.sql",
    "background_pause.sql",
    "notifications_pause.sql",
    "community_pause.sql",
    "education_pause.sql",
    "member_store_pause.sql",
    "competition_rewards_pause.sql",
    "member_benefits_pause.sql",
    "competition_scoring_pause.sql",
    "competition_short_closeout_worker_pause.sql",
    "competition_short_market_worker_pause.sql",
    "competition_short_intraday_pause.sql",
    "competition_short_live_expense_worker_pause.sql",
    "competition_short_risk_worker_pause.sql",
    "competition_short_borrow_import_pause.sql",
    "competition_recap_pause.sql",
    "competition_ai_pause.sql",
    "competition_pick_ai_pause.sql",
    "trade_journal_pause.sql",
    "competition_admin_pause.sql",
    "competition_roster_admin_pause.sql",
    "competition_pause.sql",
    "research_journal_pause.sql",
    "replay_journal_pause.sql",
    "simulation_ledger_pause.sql",
    "worker_access_pause.sql",
)


@dataclass(frozen=True)
class ReleaseBatch:
    enable: tuple[str, ...]
    pause: tuple[str, ...]


def paired_batch(*names):
    return ReleaseBatch(tuple(f"{name}_enable.sql" for name in names),
                        tuple(f"{name}_pause.sql" for name in reversed(names)))


RELEASE_BATCHES = {
    "account-watchlist": paired_batch("account_watchlist"),
    "account-research-notes": paired_batch("account_research_notes"),
    "account-session-guard": paired_batch("account_session_guard"),
    "account-deletion-request": paired_batch("account_deletion_request"),
    "portfolio-risk-watch": paired_batch("portfolio_risk_watch"),
    "radar-watch": paired_batch("radar_watch"),
    "research-ai-jobs": paired_batch("research_ai_jobs"),
    "edgar-financials": paired_batch("edgar_financials"),
    "taiwan-financials": paired_batch("taiwan_financials"),
    "backtest-jobs": paired_batch("backtest_jobs"),
    "worker-telemetry": paired_batch("worker_telemetry"),
    "permissions": paired_batch("platform_access"),
    "research-journal": paired_batch("research_journal"),
    "research-archive": paired_batch("research_strategy_archive"),
    "hedge-grid-archive": paired_batch("hedge_grid_archive"),
    "hedge-grid-watch": paired_batch("hedge_grid_watch"),
    "taiwan-close": ReleaseBatch(("market_closes_enable.sql", "market_closes_worker_role.sql"),
                                 ("market_closes_pause.sql",)),
    "taiwan-close-read": ReleaseBatch(("market_closes_enable.sql",), ("market_closes_read_pause.sql",)),
    "competition-taiwan-close-sync": paired_batch("competition_taiwan_close_sync"),
    "us-close": ReleaseBatch(("us_market_closes_enable.sql", "us_market_closes_worker.sql"),
                             ("us_market_closes_pause.sql",)),
    "simulation": paired_batch("simulation_ledger", "replay_journal", "trade_journal"),
    "simulation-paper": paired_batch("simulation_ledger"),
    "simulation-shared-close": paired_batch("simulation_shared_close"),
    "replay-journal": paired_batch("replay_journal"),
    "member-education": paired_batch("member_benefits", "member_store", "education"),
    "education-progress": paired_batch("education_progress"),
    "member-benefits": paired_batch("member_benefits"),
    "member-account-export": paired_batch("member_account_export"),
    "trade-account-export": paired_batch("trade_account_export"),
    "competition-short-account-export": paired_batch("competition_short_account_export"),
    "competition-short-recap": paired_batch("competition_short_recap"),
    "competition-short-journal": paired_batch("competition_short_journal"),
    "competition-short-fee-portal": paired_batch("competition_short_fee_portal"),
    "competition-short-dividend-portal": paired_batch("competition_short_dividend_portal"),
    "competition-short-cover-payment": paired_batch("competition_short_cover_payment"),
    "competition-short-policy": paired_batch("competition_short_policy"),
    "competition-short-closeout-worker": paired_batch("competition_short_closeout_worker"),
    "competition-short-market-worker": paired_batch("competition_short_market_worker"),
    "competition-short-intraday": paired_batch("competition_short_intraday"),
    "competition-short-live-expense-worker": paired_batch("competition_short_live_expense_worker"),
    "competition-short-risk-worker": paired_batch("competition_short_risk_worker"),
    "competition-short-borrow-import": paired_batch("competition_short_borrow_import"),
    "competition-short-portal": paired_batch("competition_short_portal"),
    "community-account-export": paired_batch("community_account_export"),
    "research-jobs-account-export": paired_batch("research_jobs_account_export"),
    "community": paired_batch("community", "notifications"),
    "community-board": paired_batch("community"),
    "notifications": paired_batch("notifications"),
    "competition": paired_batch("competition", "competition_admin", "competition_roster_admin",
                                  "competition_scoring", "competition_rewards", "competition_recap"),
    "competition-ai": ReleaseBatch(
        ("competition_ai_enable.sql", "competition_pick_ai_enable.sql"),
        ("competition_pick_ai_pause.sql", "competition_ai_pause.sql", "competition_ai_workers_pause.sql"),
    ),
    "competition-short-ai": paired_batch("competition_short_ai"),
    "background": ReleaseBatch(
        ("background_admin_enable.sql", "monitoring_enable.sql", "background_worker_role.sql",
         "background_quote_worker_role.sql", "simulation_ledger_quote_role.sql"),
        ("monitoring_pause.sql", "simulation_shared_close_pause.sql", "background_quote_pause.sql",
         "background_pause.sql", "background_workers_pause.sql"),
    ),
    "competition-schedule": ReleaseBatch(
        ("competition_scheduler_role.sql", "competition_settlement_scheduler_enable.sql",
         "competition_rewards_background_enable.sql", "member_points_scheduler_role.sql"),
        ("competition_rewards_background_pause.sql", "competition_settlement_scheduler_pause.sql",
         "competition_schedule_workers_pause.sql"),
    ),
}


OPTIONAL_INSTALL = {
    "simulation-shared-close": ("simulation_shared_close_install.sql",),
    "competition-taiwan-close-sync": ("competition_taiwan_close_sync_install.sql",),
    "account-watchlist": ("account_watchlist_install.sql",),
    "account-research-notes": ("account_research_notes_install.sql",),
    "account-session-guard": ("account_session_guard_install.sql",),
    "account-deletion-request": ("account_deletion_request_install.sql",),
    "account-retention-audit": ("account_retention_audit_install.sql",),
    "account-p0-erasure": ("account_p0_erasure_install.sql",),
    "account-private-erasure": ("account_private_erasure_install.sql",),
    "account-community-erasure": ("account_community_erasure_install.sql",),
    "account-competition-erasure": ("account_competition_erasure_install.sql",),
    "account-operator-erasure": ("account_operator_erasure_install.sql",),
    "account-legacy-erasure": ("account_legacy_erasure_install.sql",),
    "account-cloud-erasure": ("account_cloud_erasure_install.sql",),
    "competition-short-policy": ("competition_short_policy_install.sql",),
    "competition-short-book": ("competition_short_book_install.sql",),
    "competition-short-execution": ("competition_short_execution_install.sql",),
    "competition-short-cost": ("competition_short_cost_install.sql",),
    "competition-short-dividends": ("competition_short_dividends_install.sql",),
    "competition-short-risk-action": ("competition_short_risk_action_install.sql",),
    "competition-short-scoring": ("competition_short_scoring_install.sql",),
    "competition-short-closeout": ("competition_short_closeout_install.sql",),
    "competition-short-closeout-worker": ("competition_short_closeout_worker_install.sql",),
    "competition-short-market-worker": ("competition_short_market_worker_install.sql",),
    "competition-short-intraday": ("competition_short_intraday_install.sql",),
    "competition-short-live-fees": ("competition_short_live_fees_install.sql",),
    "competition-short-live-expense-worker": ("competition_short_live_expense_worker_install.sql",),
    "competition-short-risk-worker": ("competition_short_risk_worker_install.sql",),
    "competition-short-borrow-import": ("competition_short_borrow_import_install.sql",),
    "competition-short-portal": ("competition_short_portal_install.sql",),
    "competition-short-ai": ("competition_short_ai_install.sql",),
    "competition-short-recap": ("competition_short_recap_install.sql",),
    "competition-short-journal": ("competition_short_journal_install.sql",),
    "competition-short-fee-portal": ("competition_short_fee_portal_install.sql",),
    "competition-short-dividend-portal": ("competition_short_dividend_portal_install.sql",),
    "competition-short-cover-payment": ("competition_short_cover_payment_install.sql",),
    "competition-short-erasure": ("competition_short_erasure_install.sql",),
    "competition-short-account-export": ("competition_short_account_export_install.sql",),
    "hedge-grid-archive": ("hedge_grid_archive_install.sql",),
    "hedge-grid-watch": ("hedge_grid_watch_install.sql",),
    "portfolio-risk-watch": ("portfolio_risk_watch_install.sql",),
    "radar-watch": ("radar_watch_install.sql",),
    "research-ai-jobs": ("research_ai_jobs_install.sql",),
    "worker-telemetry": ("worker_telemetry_install.sql",),
    "edgar-financials": ("edgar_financials_install.sql",),
    "taiwan-financials": ("taiwan_financials_install.sql",),
    "backtest-jobs": ("backtest_jobs_install.sql",),
    "member-account-export": ("member_account_export_install.sql",),
    "trade-account-export": ("trade_account_export_install.sql",),
    "community-account-export": ("community_account_export_install.sql",),
    "research-jobs-account-export": ("research_jobs_account_export_install.sql",),
}


COMPETITION_OPERATION_BATCHES = (
    "competition-short-portal",
    "competition-short-ai",
    "competition-ai",
    "competition-short-fee-portal",
    "competition-short-dividend-portal",
    "competition-short-cover-payment",
    "competition-short-borrow-import",
    "competition-short-policy",
    "competition-short-risk-worker",
    "competition-short-live-expense-worker",
    "competition-short-intraday",
    "competition-short-market-worker",
    "competition-short-closeout-worker",
    "competition-taiwan-close-sync",
    "competition",
)


def _profile_sql(mode, batch=None):
    if mode == "install" and batch is None:
        return INSTALL
    if mode == "install" and batch in OPTIONAL_INSTALL:
        return OPTIONAL_INSTALL[batch]
    if mode == "pause" and batch is None:
        return PAUSE
    if mode == "pause" and batch == "competition-operations":
        return (*(file for name in COMPETITION_OPERATION_BATCHES for file in RELEASE_BATCHES[name].pause),
                "competition_event_worker_pause.sql")
    if mode == "restore-pause" and batch is None:
        return (*PAUSE,"restore_expire_leases_and_auth_actions.sql")
    if mode in ("enable", "pause") and batch in RELEASE_BATCHES:
        selected = RELEASE_BATCHES[batch]
        return selected.enable if mode == "enable" else selected.pause
    raise ValueError("安裝可選完整候選或個別批次，啟用請指定批次，停用可選擇單一或全部。還原後停用只支援全站。")


def build_bundle(files, *, hosted=False):
    sections = []
    for name in files:
        lines = (ROOT / name).read_text(encoding="utf-8").strip().splitlines()
        if lines[0].lower() != "begin;" or lines[-1].lower() != "commit;":
            raise ValueError(f"{name} must have an outer transaction")
        if any(line.strip().lower() in ("begin;", "commit;", "rollback;") for line in lines[1:-1]):
            raise ValueError(f"{name} contains an unexpected transaction boundary")
        sections.append(f"-- {name}\n" + "\n".join(lines[1:-1]).strip())
    content = "\n\n".join(sections)
    return content + "\n" if hosted else "begin;\n\n" + content + "\n\ncommit;\n"


def main():
    parser = argparse.ArgumentParser(description="輸出隔離候選的安裝、逐批啟用或保留資料的停用 SQL。")
    parser.add_argument("mode", choices=("install", "enable", "pause", "restore-pause"))
    parser.add_argument("--batch", choices=tuple(dict.fromkeys(
        (*RELEASE_BATCHES, *OPTIONAL_INSTALL, "competition-operations")
    )))
    parser.add_argument("--hosted", action="store_true", help="供會自行管理交易的遷移執行器使用。")
    args = parser.parse_args()
    try:
        files = _profile_sql(args.mode, args.batch)
    except ValueError as error:
        parser.error(str(error))
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(build_bundle(files, hosted=args.hosted))


if __name__ == "__main__":
    main()
