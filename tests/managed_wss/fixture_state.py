"""Purely synthetic account sessions, confined to a loopback QA process."""
from hashlib import sha256
import re
from secrets import token_urlsafe
from threading import Lock
from time import monotonic, time
from uuid import UUID

COOKIE = "__Host-zhengxu-qa"
_sessions = {}
_lock = Lock()
COHORT = {"a":1, "b":2}


def digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
        return None
    return sha256(value.encode("ascii")).digest()


def issue(cohort, previous):
    if cohort not in COHORT:
        raise ValueError("Not a synthetic fixture")
    value = token_urlsafe(32)
    with _lock:
        _sessions.pop(digest(previous), None)
        _sessions[digest(value)] = COHORT[cohort], monotonic() + 120
    return value


def resolve(value):
    with _lock:
        key = digest(value)
        record = _sessions.get(key)
        if record is None:
            return None
        owner, valid_until = record
        if monotonic() >= valid_until:
            _sessions.pop(key, None)
            return None
    return {"id":owner, "supabase_user_id":str(UUID(int=owner)), "username":f"QA-{owner}",
            "access_token":"not-a-real-token", "access_expires_at":time()+60}


def revoke(value):
    with _lock:
        _sessions.pop(digest(value), None)
    return True
