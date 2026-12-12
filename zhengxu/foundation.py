"""Account boundaries, operation events and service errors shared across modules."""

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import os
from urllib.parse import urlsplit
from uuid import UUID


FORMAL_FRONTEND_FEATURES = frozenset({
    "GVI_ACCOUNT_RESEARCH_EXPORT",
    "GVI_COMMUNITY",
    "GVI_COMMUNITY_ADMIN",
    "GVI_EDUCATION",
    "GVI_GRID_WORKSPACE",
    "GVI_HEDGE_GRID",
    "GVI_HEDGE_GRID_AI",
    "GVI_HEDGE_GRID_ARCHIVE",
    "GVI_HISTORICAL_REPLAY",
    "GVI_MEMBER_BENEFITS",
    "GVI_NOTIFICATIONS",
    "GVI_PLATFORM_MODULE_ACCESS",
    "GVI_PORTFOLIO_ADJUSTED_PERFORMANCE",
    "GVI_RESEARCH_AI_PLAN",
    "GVI_RESEARCH_OFFICIAL_CLOSE",
    "GVI_RESEARCH_JOURNAL",
    "GVI_REPLAY_JOURNAL",
    "GVI_RESEARCH_STRATEGY_ARCHIVE",
    "GVI_TAIWAN_MARKET_CLOSES",
})


@dataclass(frozen=True)
class AccountScope:
    local_id: int
    cloud_id: UUID | None

    @classmethod
    def from_session(cls, account):
        if not isinstance(account, dict) or type(account.get("id")) is not int or account["id"] <= 0:
            raise ValueError("Invalid account scope")
        return cls(account["id"], cloud_identifier(account.get("supabase_user_id")))

    def matches_cloud(self, configured_id):
        return self.cloud_id is not None and self.cloud_id == cloud_identifier(configured_id)


def cloud_identifier(value):
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            pass
    return None


def feature_enabled(name):
    configured = os.environ.get(name)
    if configured is not None:
        return configured == "1"
    if name not in FORMAL_FRONTEND_FEATURES:
        return False

    import streamlit as st

    # This controls frontend visibility. The data APIs still enforce access.
    try:
        address = urlsplit(st.context.url or "")
    except ValueError:
        return False
    return address.scheme == "https" and address.netloc == "my-gvi.streamlit.app"


class Failure(str, Enum):
    AUTH = "authentication"
    FORBIDDEN = "permission"
    UNAVAILABLE = "unavailable"


class ServiceReadError(RuntimeError):
    def __init__(self, status=None):
        self.reason = (
            Failure.AUTH if status == 401 else Failure.FORBIDDEN if status == 403
            else Failure.UNAVAILABLE
        )
        super().__init__(self.reason.value)


def failure_message(error, fallback):
    if isinstance(error, ServiceReadError):
        if error.reason is Failure.AUTH:
            return "登入狀態已失效。請重新登入後再試。"
        if error.reason is Failure.FORBIDDEN:
            return "目前帳號無法讀取這項資料。"
    return fallback


ACTIVITY_KEY = "platform_module_activity"
ACTIVITY_LIMIT = 30


@dataclass(frozen=True)
class ModuleEvent:
    occurred_at: datetime
    source: str | None
    target: str
    status: str


def _activity(session, scope):
    state = session.get(ACTIVITY_KEY)
    if not isinstance(state, dict) or state.get("owner") != scope:
        state = {"owner": scope, "current": None, "events": []}
        session[ACTIVITY_KEY] = state
    return state


def record_module_event(session, scope, target, status="已開啟"):
    state = _activity(session, scope)
    current = state["current"]
    if current == (target, status):
        return
    source = current[0] if current else None
    state["current"] = (target, status)
    state["events"] = [
        ModuleEvent(datetime.now(timezone.utc), source, target, status),
        *state["events"][:ACTIVITY_LIMIT - 1],
    ]


def record_module_action(session, scope, label, status):
    state = _activity(session, scope)
    current = state["current"]
    state["events"] = [
        ModuleEvent(datetime.now(timezone.utc), current[0] if current else None, label, status),
        *state["events"][:ACTIVITY_LIMIT - 1],
    ]


def module_events(session, scope):
    return tuple(_activity(session, scope)["events"])
