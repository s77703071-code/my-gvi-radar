"""Local HTTPS session reference fixture. No production account or application wiring."""
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
from secrets import token_urlsafe
import ssl

COOKIE = "__Host-gvi-qa-session"
_COOKIE_FLAGS = "Path=/; Secure; HttpOnly; SameSite=Strict"
_HANDLE = re.compile(r"[A-Za-z0-9_-]{43}")
TTL = 900


@dataclass(frozen=True)
class SyntheticAccount:
    subject: str
    password: str
    private_note: str


def _digest(handle):
    return sha256(handle.encode("ascii")).digest()


def _cookie(value, age):
    return f"{COOKIE}={value}; {_COOKIE_FLAGS}; Max-Age={age}"


def loopback_https(cert, key, *, accounts, clock):
    """Bind only loopback; credentials and session records remain synthetic and in memory."""
    issued = {}
    active_accounts = {value.subject: value for value in accounts.values()}

    class Probe(BaseHTTPRequestHandler):
        # Even synthetic cookie values and identifiers do not go in request logs.
        def log_message(self, *args):
            pass

        def _send(self, status, data, *, cookie=None):
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            if cookie is not None:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def _valid_host(self):
            return self.headers.get_all("Host") == [f"127.0.0.1:{self.server.server_port}"]

        def _same_origin(self):
            return self.headers.get_all("Origin") == [f"https://127.0.0.1:{self.server.server_port}"]

        def _handle_key(self):
            headers = self.headers.get_all("Cookie") or []
            if len(headers) != 1:
                return None
            jar = SimpleCookie()
            try:
                jar.load(headers[0])
            except CookieError:
                return None
            value = jar[COOKIE].value if COOKIE in jar else ""
            return _digest(value) if _HANDLE.fullmatch(value) else None

        def _read_json(self):
            length = self.headers.get("Content-Length", "")
            if not length.isascii() or not length.isdecimal() or len(length) > 4:
                raise ValueError("bad content length")
            count = int(length)
            if count <= 0 or count > 1024 or self.headers.get_content_type() != "application/json":
                raise ValueError("bad body")
            data = json.loads(self.rfile.read(count))
            if type(data) is not dict:
                raise ValueError("not an object")
            return data

        def do_GET(self):
            if not self._valid_host():
                return self._send(400, {"status": "bad_host"})
            if self.path != "/account":
                return self._send(404, {"status": "not_found"})
            handle_key = self._handle_key()
            record = issued.get(handle_key)
            if record is not None:
                subject, expires = record
                if clock() >= expires:
                    issued.pop(handle_key, None)
                else:
                    owner = active_accounts.get(subject)
                    if owner is not None:
                        return self._send(200, {"subject": subject, "note": owner.private_note})
            return self._send(401, {"status": "signed_out"})

        def do_POST(self):
            if not self._valid_host() or not self._same_origin():
                return self._send(403, {"status": "blocked_origin"})
            if self.path == "/logout":
                issued.pop(self._handle_key(), None)
                return self._send(200, {"status": "signed_out"}, cookie=_cookie("", 0))
            if self.path != "/login":
                return self._send(404, {"status": "not_found"})
            try:
                data = self._read_json()
                name, password = data.get("name"), data.get("password")
                owner = accounts.get(name) if isinstance(name, str) else None
                accepted = (owner is not None and isinstance(password, str) and
                            compare_digest(password.encode("utf-8"), owner.password.encode("utf-8")))
            except (ValueError, UnicodeError):
                return self._send(400, {"status": "invalid_request"})
            if not accepted:
                return self._send(401, {"status": "signed_out"})
            issued.pop(self._handle_key(), None)
            handle = token_urlsafe(32)
            issued[_digest(handle)] = (owner.subject, clock() + TTL)
            return self._send(200, {"status": "signed_in"}, cookie=_cookie(handle, TTL))

    server = HTTPServer(("127.0.0.1", 0), Probe)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(cert, key)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    return server
