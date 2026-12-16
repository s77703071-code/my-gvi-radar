"""Restricted staging-only account adapter. No production entry point imports this module."""
from dataclasses import dataclass, field
from hashlib import sha256
import re
from secrets import token_urlsafe
from threading import Lock
from time import time
from uuid import UUID

from ops.staging_auth_lifecycle import ProbeError, REVOKED, SessionPair, checked_identity, pair_from_response, request
from zhengxu.foundation import ServiceReadError

COOKIE = "__Host-zhengxu-stage"
MAX_SESSION = 15 * 60
REFRESH_MARGIN = 60


def digest(handle):
    if not isinstance(handle, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", handle):
        return None
    return sha256(handle.encode("ascii")).digest()


@dataclass(repr=False)
class Entry:
    owner: str
    pair: SessionPair
    deadline: float
    access_expires: float
    revoked: bool = False
    lock: Lock = field(default_factory=Lock)


class StagingSessions:
    def __init__(self, public_key, allowed_users, *, transport=request, clock=time):
        if not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", public_key):
            raise ValueError("The staging publishable key is required.")
        users = tuple(str(UUID(u)) for u in allowed_users)
        if len(users) != 2 or len(set(users)) != 2:
            raise ValueError("Exactly two existing staging QA accounts are required.")
        self._key, self._clock, self._transport = public_key, clock, transport
        self._slots = {owner: number for number, owner in enumerate(users,1)}
        self._sessions = {}
        self._lock = Lock()

    def _send(self, method, path, **kwargs):
        return self._transport(method, path, self._key, **kwargs)

    def _exchange(self, grant, payload):
        status,data = self._send("POST","/auth/v1/token?grant_type="+grant,payload=payload)
        pair = pair_from_response(status,data,"Auth 驗證")
        if type(data.get("expires_in")) is not int or not 5 <= data["expires_in"] <= 86400:
            raise ProbeError("隔離 Auth 回傳無法確認的有效期")
        return pair, data, self._clock()+data["expires_in"]

    def _logout(self, pair):
        status,_ = self._send("POST","/auth/v1/logout?scope=local",token=pair.access)
        return status in (200,204)

    def issue(self, email, password, owner):
        """Called only after hidden input on a trusted operator's terminal."""
        if owner not in self._slots:
            raise ValueError("Not an allowlisted staging QA account.")
        pair,data,expires = self._exchange("password",{"email":email,"password":password})
        try:
            checked_identity(self._key,pair,owner,self._transport)
        except ProbeError:
            try:
                self._logout(pair)
            except ProbeError:
                pass
            raise
        handle=token_urlsafe(32)
        entry=Entry(owner,pair,self._clock()+MAX_SESSION,expires)
        with self._lock:
            self._sessions[digest(handle)]=entry
        return handle

    def _entry(self, handle):
        with self._lock:
            return self._sessions.get(digest(handle))

    def resolve(self, handle, *, force_refresh=False):
        entry=self._entry(handle)
        if entry is None:
            return None
        with entry.lock:
            if entry.revoked or entry.deadline <= self._clock():
                return None
            try:
                if force_refresh or entry.access_expires-self._clock() <= REFRESH_MARGIN:
                    pair, _, expires=self._exchange("refresh_token",{"refresh_token":entry.pair.refresh})
                    # Retain rotated credentials for cleanup; never show data until /user confirms the same owner.
                    entry.pair,entry.access_expires=pair,expires
                checked_identity(self._key,entry.pair,entry.owner,self._transport)
            except ProbeError:
                raise ServiceReadError() from None
            if entry.deadline <= self._clock() or entry.access_expires <= self._clock():
                return None
            slot=self._slots[entry.owner]
            return {"id":slot, "supabase_user_id":entry.owner, "username":f"QA-{slot}",
                    "access_token":entry.pair.access,"access_expires_at":entry.access_expires}

    def read_watchlist_size(self, account):
        status,receipt=self._send("POST","/rest/v1/rpc/gvi_read_account_watchlist",
                                  token=account["access_token"],payload={},api=True)
        if status != 200 or not isinstance(receipt,dict) or type(receipt.get("revision")) is not int:
            raise ServiceReadError()
        return len({code for code in receipt.get("codes") or [] if isinstance(code,str) and code})

    def revoke(self, handle):
        entry=self._entry(handle)
        if entry is None:
            return True
        with entry.lock:
            # Local denial happens even if the upstream provider is unreachable.
            entry.revoked=True
            try:
                receipt=self._logout(entry.pair)
                if receipt:
                    status,data=self._send("POST","/auth/v1/token?grant_type=refresh_token",
                                           payload={"refresh_token":entry.pair.refresh})
                    if status == 200:
                        unexpected=pair_from_response(status,data,"確認隔離登出")
                        self._logout(unexpected)
                        return False
                    receipt=(status in (400,401,403) and isinstance(data,dict)
                             and (data.get("error_code") or data.get("code")) in REVOKED)
            except ProbeError:
                return False
            if receipt:
                with self._lock:
                    self._sessions.pop(digest(handle),None)
            return receipt
