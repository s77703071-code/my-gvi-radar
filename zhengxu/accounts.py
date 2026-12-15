"""Account identity, recovery and authenticated platform requests."""

from base64 import urlsafe_b64decode
import hashlib
import hmac
import json
import os
import pandas as pd
import re
import requests
import secrets
import sqlite3
import streamlit as st
import time
import unicodedata

from .research_ai import (
    get_gmail_secret_values,
    send_gmail_report,
)
from .foundation import AccountScope, cloud_identifier
from .storage import (
    DB_FILE,
)


def _email_challenge_digest(code, salt_hex):
    # Protects one-time email challenges only, never an account password.
    return hashlib.pbkdf2_hmac(
        "sha256", code.encode("utf-8"), bytes.fromhex(salt_hex), 310_000
    ).hex()


def _supabase_auth_config():
    """Read Supabase Auth credentials from Streamlit Secrets or environment."""
    try:
        url = str(st.secrets.get("SUPABASE_URL", "") or "").strip().rstrip("/")
        key = str(st.secrets.get("SUPABASE_ANON_KEY", "") or "").strip()
    except Exception:
        url, key = "", ""
    url = url or os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = key or os.environ.get("SUPABASE_ANON_KEY", "").strip()
    if not url or not key:
        raise RuntimeError(
            "尚未設定 Supabase。請在 Streamlit Cloud → Settings → Secrets 設定 "
            "SUPABASE_URL 與 SUPABASE_ANON_KEY。"
        )
    if not re.match(r"^https://[A-Za-z0-9.-]+$", url):
        raise RuntimeError("SUPABASE_URL 格式不正確，請確認是 Supabase 專案 URL。")
    return url, key


def _supabase_auth_request(path, payload=None, access_token=None, method="POST"):
    url, anon_key = _supabase_auth_config()
    headers = {"apikey": anon_key, "Content-Type": "application/json"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    else:
        headers["Authorization"] = f"Bearer {anon_key}"
    response = requests.request(
        method.upper(),
        f"{url}/auth/v1/{path.lstrip('/')}",
        headers=headers,
        json=payload,
        timeout=20,
        allow_redirects=False,
    )
    try:
        body = response.json()
    except Exception:
        body = {}
    if not 200 <= response.status_code < 300:
        message = body.get("msg") or body.get("message") or body.get("error_description") or body.get("error")
        if response.status_code in (400, 401, 422):
            raise ValueError(str(message or "帳號或密碼不正確。"))
        raise RuntimeError(str(message or f"Supabase Auth 連線失敗（HTTP {response.status_code}）。"))
    return body


def _stable_local_user_id(auth_user_id):
    """Stable positive integer for legacy SQLite user_id columns; derived from Supabase UUID."""
    digest = hashlib.sha256(str(auth_user_id).encode("utf-8")).hexdigest()
    return int(digest[:15], 16)


def _ensure_local_account(auth_user):
    """Create a local compatibility row; credentials remain exclusively in Supabase Auth."""
    auth_id = str(auth_user.get("id") or "").strip()
    if not auth_id:
        raise RuntimeError("Supabase 沒有回傳有效的使用者 ID。")
    metadata = auth_user.get("user_metadata") or auth_user.get("user", {}).get("user_metadata") or {}
    email = str(auth_user.get("email") or auth_user.get("user", {}).get("email") or "").strip().lower()
    username = str(metadata.get("username") or email.split("@")[0] or "user").strip()
    user_id = _stable_local_user_id(auth_id)
    defaults = {
        "target_stock_pct": 40.0, "target_bond_pct": 50.0,
        "target_cash_pct": 10.0, "rebalance_threshold_pct": 5.0,
        "drawdown_warning_pct": 8.0, "drawdown_review_pct": 12.0,
        "drawdown_limit_pct": 15.0, "minimum_cash_twd": 0.0,
    }
    salt = os.urandom(16).hex()
    # Legacy NOT NULL schema: random compatibility placeholder; never verified.
    placeholder_hash = secrets.token_hex(32)
    with sqlite3.connect(DB_FILE, timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT id FROM app_users WHERE id=?", (user_id,)).fetchone()
        if not existing:
            local_name = username[:32]
            conflict = conn.execute(
                "SELECT 1 FROM app_users WHERE username=? COLLATE NOCASE", (local_name,)
            ).fetchone()
            if conflict:
                local_name = f"{username[:22]}_{str(user_id)[-8:]}"
            conn.execute(
                "INSERT INTO app_users(id,username,email,password_salt,password_hash,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (user_id, local_name, email, salt, placeholder_hash,
                 pd.Timestamp.now().isoformat(timespec="seconds")),
            )
        for key, value in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO portfolio_user_settings(user_id,setting_key,setting_value) "
                "VALUES(?,?,?)", (user_id, key, value)
            )
        conn.commit()
    return user_id, username, email


def _register_account(username, password, email):
    """Register through Supabase Auth; never store a reusable password hash locally."""
    result = _supabase_auth_request(
        "signup",
        {"email": email, "password": password, "data": {"username": username}},
    )
    auth_user = result.get("user") or {}
    session = result.get("session")
    # Supabase may require email confirmation before creating a session.
    if not session or not auth_user.get("id"):
        return None
    user_id, _, _ = _ensure_local_account(auth_user)
    return user_id


def _auth_expiry(result, requested_at):
    expires_at = result.get("expires_at")
    expires_in = result.get("expires_in")
    if type(expires_at) is not int or expires_at <= 0:
        return requested_at + expires_in if type(expires_in) is int and expires_in > 0 else None
    return expires_at


def _refresh_account_session(account, *, request=None, clock=None):
    """Rotate an expiring session using Supabase, without persisting refresh credentials."""
    request = _supabase_auth_request if request is None else request
    clock = time.time if clock is None else clock
    now = clock()
    expires_at = account.get("access_expires_at")
    if expires_at is None or expires_at > now + 90:
        return account
    refresh_token = account.get("refresh_token")
    owner = cloud_identifier(account.get("supabase_user_id"))
    if not owner or not isinstance(refresh_token, str) or not refresh_token.strip():
        return account if expires_at > now else None
    retry_after = account.get("_refresh_retry_after", 0)
    if retry_after > now:
        return account if expires_at > now else None
    try:
        result = request("token?grant_type=refresh_token", {"refresh_token": refresh_token})
    except ValueError:
        return None
    except (RuntimeError, requests.RequestException):
        return {**account, "_refresh_retry_after": clock() + 20} if expires_at > clock() else None
    if not isinstance(result, dict) or not isinstance(result.get("user"), dict):
        return None
    new_expiry = _auth_expiry(result, now)
    access_token, next_refresh = result.get("access_token"), result.get("refresh_token")
    if (cloud_identifier(result["user"].get("id")) != owner
            or new_expiry is None or new_expiry <= max(clock(), expires_at)
            or not all(isinstance(token, str) and token.strip() for token in (access_token, next_refresh))):
        return None
    updated = {**account, "access_token": access_token,
               "refresh_token": next_refresh, "access_expires_at": new_expiry}
    updated.pop("_refresh_retry_after", None)
    return updated


def _verify_account(email, password):
    """Authenticate with Supabase; login identifier is the registered email address."""
    requested_at = time.time()
    try:
        result = _supabase_auth_request(
            "token?grant_type=password", {"email": email, "password": password}
        )
    except (ValueError, RuntimeError):
        return None
    auth_user = result.get("user") or {}
    if not auth_user.get("id"):
        return None
    expires_at = _auth_expiry(result, requested_at)
    if expires_at is not None and expires_at <= time.time():
        return None
    try:
        user_id, username, user_email = _ensure_local_account(auth_user)
    except Exception:
        return None
    return {
        "id": user_id,
        "username": username,
        "email": user_email,
        "supabase_user_id": str(auth_user["id"]),
        "access_token": result.get("access_token", ""),
        "refresh_token": result.get("refresh_token", ""),
        "access_expires_at": expires_at,
        "display_name": _profile_display_name(auth_user),
    }


def _normalize_display_name(value):
    if not isinstance(value, str):
        raise ValueError("請輸入顯示名稱。")
    name = unicodedata.normalize("NFC", value).strip()
    if (not 1 <= len(name) <= 32
            or not all(ch in " _-." or unicodedata.category(ch)[0] in ("L", "M", "N") for ch in name)
            or not any(ch.isalnum() for ch in name)):
        raise ValueError("顯示名稱需為 1 至 32 個字，可用文字、數字、空格、句點、連字號和底線。")
    return name


def _profile_display_name(auth_user):
    metadata = auth_user.get("user_metadata")
    try:
        return _normalize_display_name(metadata.get("display_name")) if isinstance(metadata, dict) else None
    except ValueError:
        return None


def read_own_auth_profile(account):
    scope = AccountScope.from_session(account)
    token = account.get("access_token")
    if scope.cloud_id is None or not isinstance(token, str) or not token.strip():
        raise RuntimeError("帳號狀態無法驗證。")
    user = _supabase_auth_request("user", access_token=token, method="GET")
    if not isinstance(user, dict) or cloud_identifier(user.get("id")) != scope.cloud_id or user.get("is_anonymous") is not False:
        raise RuntimeError("帳號與登入憑證不符。")
    return user


def update_own_display_name(account, requested):
    """Update display metadata after verifying that the token belongs to the current account."""
    value = _normalize_display_name(requested)
    user = read_own_auth_profile(account)
    token = account["access_token"]
    updated = _supabase_auth_request("user", {"data": {"display_name": value}}, access_token=token, method="PUT")
    if (not isinstance(updated, dict) or cloud_identifier(updated.get("id")) != cloud_identifier(user["id"])
            or _profile_display_name(updated) != value):
        raise RuntimeError("目前無法確認顯示名稱已儲存。")
    return value


DUAL_GRID_PROJECT_REF = "aytlgxlbbetzxilyeuho"
DUAL_GRID_SUPABASE_URL = f"https://{DUAL_GRID_PROJECT_REF}.supabase.co"
STAGING_SUPABASE_PROJECT_REF = "hwvdfzqtsjeduorbvnpw"


def _dual_grid_public_api_key(key, project_ref=DUAL_GRID_PROJECT_REF):
    if re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", key):
        return True
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", key):
        return False
    encoded = key.split(".")[1]
    try:
        claims = json.loads(urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    except ValueError:
        return False
    return (isinstance(claims, dict) and claims.get("role") == "anon"
            and claims.get("ref") == project_ref)


def _dual_grid_permission_request(account, route, payload=None):
    try:
        scope = AccountScope.from_session(account)
    except ValueError:
        return 401, None
    token = account.get("access_token")
    if scope.cloud_id is None or not isinstance(token, str) or not token.strip():
        return 401, None
    try:
        url, key = _supabase_auth_config()
    except RuntimeError:
        return 0, None
    if url == DUAL_GRID_SUPABASE_URL:
        project_ref = DUAL_GRID_PROJECT_REF
    elif (url == f"https://{STAGING_SUPABASE_PROJECT_REF}.supabase.co"
          and route == "read_module_access" and payload is None):
        project_ref = STAGING_SUPABASE_PROJECT_REF
    else:
        return 0, None
    if not _dual_grid_public_api_key(key, project_ref):
        return 0, None

    method = "GET" if payload is None else "POST"
    profile = "Accept-Profile" if method == "GET" else "Content-Profile"
    try:
        response = requests.request(
            method, f"{url}/rest/v1/rpc/{route}",
            headers={"apikey": key, "Authorization": f"Bearer {token}", profile: "gvi_access_api"},
            json=payload, timeout=(5, 12), allow_redirects=False,
        )
        return response.status_code, response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return 0, None


def _request_supabase_password_reset(email):
    """Ask Supabase Auth to send its recovery email."""
    _supabase_auth_request("recover", {"email": email})


def _complete_supabase_password_reset(email, token, new_password):
    """Verify Supabase recovery OTP, then set a new password using its short-lived token."""
    verified = _supabase_auth_request(
        "verify", {"type": "recovery", "email": email, "token": token}
    )
    access_token = str(verified.get("access_token") or "")
    if not access_token:
        raise ValueError("驗證碼無效或已逾時，請重新寄送密碼重設信。")
    _supabase_auth_request(
        "user", {"password": new_password}, access_token=access_token, method="PUT"
    )


def _request_account_code(user_id, purpose, email=None):
    """Send a short-lived one-time code for password reset or email binding."""
    user_id = int(user_id)
    now = time.time()
    with sqlite3.connect(DB_FILE, timeout=30) as conn:
        row = conn.execute("SELECT email FROM app_users WHERE id=?", (user_id,)).fetchone()
        if not row:
            return False
        target_email = str(email or row[0] or "").strip().lower()
        if not target_email:
            return False
        previous = conn.execute(
            "SELECT sent_at FROM account_email_challenges WHERE user_id=? AND purpose=?",
            (user_id, purpose),
        ).fetchone()
        if previous and now - float(previous[0]) < 60:
            return False
    code = f"{secrets.randbelow(1_000_000):06d}"
    salt = os.urandom(16).hex()
    digest = _email_challenge_digest(code, salt)
    with sqlite3.connect(DB_FILE, timeout=30) as conn:
        conn.execute(
            "INSERT INTO account_email_challenges(user_id,purpose,pending_email,code_salt,code_hash,expires_at,sent_at,attempts) "
            "VALUES(?,?,?,?,?,?,?,0) ON CONFLICT(user_id,purpose) DO UPDATE SET "
            "pending_email=excluded.pending_email,code_salt=excluded.code_salt,code_hash=excluded.code_hash,"
            "expires_at=excluded.expires_at,sent_at=excluded.sent_at,attempts=0",
            (user_id, purpose, target_email if purpose == "bind_email" else None,
             salt, digest, now + 600, now),
        )
        conn.commit()
    try:
        sender, app_password = get_gmail_secret_values(st.secrets)
        if not sender or not app_password:
            raise RuntimeError("尚未設定 Gmail 寄件資料。請在 Streamlit Secrets 設定 [gmail] sender_email 與 app_password。")
        purpose_text = "密碼重設" if purpose == "password_reset" else "信箱驗證"
        send_gmail_report(
            target_email, f"操盤終端{purpose_text}驗證碼",
            f"您的驗證碼是：{code}\n\n驗證碼 10 分鐘內有效，請勿提供給他人。若非本人操作，請忽略此信。",
            sender, app_password,
        )
    except Exception:
        with sqlite3.connect(DB_FILE) as conn:
            conn.execute("DELETE FROM account_email_challenges WHERE user_id=? AND purpose=?", (user_id, purpose))
            conn.commit()
        raise
    return True


def _check_email_code(user_id, purpose, code):
    now = time.time()
    with sqlite3.connect(DB_FILE, timeout=30) as conn:
        row = conn.execute(
            "SELECT pending_email,code_salt,code_hash,expires_at,attempts FROM account_email_challenges "
            "WHERE user_id=? AND purpose=?", (int(user_id), purpose),
        ).fetchone()
        if not row:
            return None
        pending_email, salt, expected, expires_at, attempts = row
        if float(expires_at) < now or int(attempts) >= 5:
            conn.execute("DELETE FROM account_email_challenges WHERE user_id=? AND purpose=?", (int(user_id), purpose))
            conn.commit()
            return None
        if not hmac.compare_digest(_email_challenge_digest(str(code).strip(), salt), expected):
            conn.execute(
                "UPDATE account_email_challenges SET attempts=attempts+1 WHERE user_id=? AND purpose=?",
                (int(user_id), purpose),
            )
            conn.commit()
            return None
        conn.execute("DELETE FROM account_email_challenges WHERE user_id=? AND purpose=?", (int(user_id), purpose))
        conn.commit()
    return pending_email if purpose == "bind_email" else True


def _confirm_recovery_email(user_id, code):
    email = _check_email_code(user_id, "bind_email", code)
    if not email:
        return False
    with sqlite3.connect(DB_FILE, timeout=30) as conn:
        conn.execute("UPDATE app_users SET email=? WHERE id=?", (email, int(user_id)))
        conn.commit()
    return True
