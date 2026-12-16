"""Opt-in QA probe. Only the existing staging project, only synthetic accounts."""
from dataclasses import dataclass, field
from getpass import getpass
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

BASE = "https://hwvdfzqtsjeduorbvnpw.supabase.co"
REVOKED = frozenset({"refresh_token_not_found", "refresh_token_already_used", "session_not_found"})


class ProbeError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@dataclass(repr=False)
class SessionPair:
    access: str = field(repr=False)
    refresh: str = field(repr=False)


def request(method, path, key, *, token=None, payload=None, api=False):
    headers = {"apikey": key, "Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if api:
        headers["Content-Profile"] = "gvi_portfolio_api"
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = Request(BASE + path, data=body, headers=headers, method=method)
    try:
        response = build_opener(NoRedirect()).open(req, timeout=12)
    except HTTPError as error:
        response = error
    except (OSError, URLError):
        raise ProbeError("無法連線至隔離專案") from None
    try:
        with response:
            raw = response.read(131072)
            data = json.loads(raw) if raw else None
            return response.code, data
    except (OSError, ValueError):
        raise ProbeError("隔離專案回應無法核對") from None


def checked_identity(key, pair, expected_id, send):
    status, user = send("GET", "/auth/v1/user", key, token=pair.access)
    if status != 200 or not isinstance(user, dict) or user.get("id") != expected_id:
        raise ProbeError("無法確認仍是同一個測試帳號")


def pair_from_response(status, body, step):
    if status != 200 or not isinstance(body, dict):
        raise ProbeError(step + "未通過")
    access, refresh = body.get("access_token"), body.get("refresh_token")
    if not all(isinstance(value, str) and value for value in (access, refresh)):
        raise ProbeError(step + "憑證未齊")
    return SessionPair(access, refresh)


def signout(key, pair, send):
    status, _ = send("POST", "/auth/v1/logout?scope=local", key, token=pair.access)
    if status not in (200, 204):
        raise ProbeError("未確認本次測試工作階段已登出")


def probe(key, email, password, expected_id, *, send=request):
    if not key.startswith("sb_publishable_") or not email.strip() or not password:
        raise ProbeError("請使用隔離專案的 publishable key 與測試帳號")
    expected_id = str(UUID(expected_id))
    pair = None
    logged_out = False
    try:
        status, data = send("POST", "/auth/v1/token?grant_type=password", key,
                            payload={"email": email, "password": password})
        pair = pair_from_response(status, data, "登入")
        checked_identity(key, pair, expected_id, send)

        status, data = send("POST", "/auth/v1/token?grant_type=refresh_token", key,
                            payload={"refresh_token": pair.refresh})
        pair = pair_from_response(status, data, "續期")
        checked_identity(key, pair, expected_id, send)
        status, receipt = send("POST", "/rest/v1/rpc/gvi_read_account_watchlist", key,
                               token=pair.access, payload={}, api=True)
        if status != 200 or not isinstance(receipt, dict) or type(receipt.get("revision")) is not int:
            raise ProbeError("以個人權限讀取自選股未通過")

        signout(key, pair, send)
        logged_out = True
        status, data = send("POST", "/auth/v1/token?grant_type=refresh_token", key,
                            payload={"refresh_token": pair.refresh})
        if status == 200:
            # An unexpected renewal is a failed check; revoke the returned test session if possible.
            signout(key, pair_from_response(status, data, "再次續期"), send)
            raise ProbeError("登出後仍可續期")
        if status not in (400, 401, 403) or not isinstance(data, dict) or (
                (data.get("error_code") or data.get("code")) not in REVOKED):
            raise ProbeError("無法確認登出後續期已因工作階段撤銷而拒絕")
        return expected_id
    finally:
        if pair is not None and not logged_out:
            signout(key, pair, send)


def main():
    if not sys.stdin.isatty():
        print("只接受互動式終端，不讀取管道或命令列中的憑證。")
        return 2
    print("只供正序隔離專案測試。不得輸入真實投資帳號或服務角色金鑰。")
    if input("使用既有 A／B 假帳號，確認後輸入 STAGING：").strip() != "STAGING":
        return 2
    try:
        key = getpass("隔離專案 publishable key：").strip()
        seen = set()
        for label in ("A", "B"):
            expected = str(UUID(getpass(f"{label} 測試帳號 Auth UUID：").strip()))
            if expected in seen:
                raise ProbeError("A、B 必須是不同帳號")
            email = getpass(f"{label} 測試 Email：").strip()
            password = getpass(f"{label} 測試密碼：")
            seen.add(probe(key, email, password, expected))
            del password
            print(f"{label}：登入、續期、讀自己的自選股和登出後拒絕續期均通過。")
    except ValueError:
        print("驗收停止：測試帳號識別格式不正確。")
        return 1
    except ProbeError as error:
        print("驗收停止：" + str(error))
        return 1
    except (KeyboardInterrupt, EOFError):
        print("驗收取消。")
        return 2
    print("這是 Supabase API 驗收，不是 Streamlit／手機整頁刷新驗收。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
