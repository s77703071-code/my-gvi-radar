"""Real loopback TLS and separate cookie jars, no network or external accounts."""
from contextlib import contextmanager
from http.cookiejar import CookieJar
import json
import shutil
import ssl
import subprocess
from threading import Thread
from urllib.error import HTTPError
from urllib.request import (
    HTTPSHandler, HTTPCookieProcessor, ProxyHandler, Request, build_opener,
)

import pytest

from _loopback_auth_protocol import COOKIE, TTL, SyntheticAccount, loopback_https

ACCOUNTS = {
    "fake-a": SyntheticAccount("qa-a", "only-fixture-a", "A 私人測試資料"),
    "fake-b": SyntheticAccount("qa-b", "only-fixture-b", "B 私人測試資料"),
}


@pytest.fixture(scope="module")
def tls_material(tmp_path_factory):
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("OpenSSL executable is required for the loopback TLS verification")
    folder = tmp_path_factory.mktemp("qa-session-tls")
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)],
                   capture_output=True, check=True, timeout=15)
    return cert, key


@contextmanager
def fixture_server(tls_material):
    cert, key = tls_material
    elapsed = [1000]
    server = loopback_https(cert, key, accounts=ACCOUNTS, clock=lambda: elapsed[0])
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    context = ssl.create_default_context(cafile=str(cert))
    origin = f"https://127.0.0.1:{server.server_port}"
    try:
        yield origin, context, elapsed
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def client(context, jar=None):
    # Each request connects over TLS; a new opener with the same jar models a full reload.
    return build_opener(ProxyHandler({}), HTTPSHandler(context=context),
                        HTTPCookieProcessor(jar if jar is not None else CookieJar()))


def request(opener, site, path, data=None, *, origin=None):
    headers = {}
    if data is not None:
        data = json.dumps(data).encode("utf-8")
        headers = {"Content-Type": "application/json", "Origin": site if origin is None else origin}
    try:
        response = opener.open(Request(site + path, data=data, headers=headers), timeout=4)
    except HTTPError as error:
        response = error
    with response:
        return response.code, response.headers, json.load(response)


def signin(opener, site, who):
    return request(opener, site, "/login", {"name": who, "password": ACCOUNTS[who].password})


def test_5_reloads_per_account_preserve_isolation_over_real_tls(tls_material):
    with fixture_server(tls_material) as (site, tls, _):
        jars = {"fake-a": CookieJar(), "fake-b": CookieJar()}
        for name, jar in jars.items():
            status, headers, body = signin(client(tls, jar), site, name)
            assert status == 200 and body == {"status": "signed_in"}
            cookie = headers["Set-Cookie"]
            assert cookie.startswith(f"{COOKIE}=")
            assert all(attr in cookie for attr in ("HttpOnly", "Secure", "Path=/", "SameSite=Strict"))
            assert "Domain=" not in cookie and "Location" not in headers
            assert ACCOUNTS[name].password not in cookie
        for _ in range(5):
            for name, jar in jars.items():
                status, headers, body = request(client(tls, jar), site, "/account")
                assert status == 200 and headers["Cache-Control"] == "no-store"
                assert body == {"subject": ACCOUNTS[name].subject, "note": ACCOUNTS[name].private_note}
        assert request(client(tls), site, "/account")[0] == 401


def test_logout_and_account_switch_hold_across_openers(tls_material):
    with fixture_server(tls_material) as (site, tls, _):
        jar_a, jar_b = CookieJar(), CookieJar()
        tab_a, tab_b = client(tls, jar_a), client(tls, jar_b)
        assert signin(tab_a, site, "fake-a")[0] == 200
        assert signin(tab_b, site, "fake-b")[0] == 200
        assert request(client(tls, jar_a), site, "/logout", {})[0] == 200
        assert request(tab_a, site, "/account")[0] == 401
        assert request(client(tls, jar_a), site, "/account")[0] == 401
        assert request(tab_b, site, "/account")[2]["subject"] == "qa-b"
        assert signin(client(tls, jar_a), site, "fake-b")[0] == 200
        assert request(tab_a, site, "/account")[2] == {"subject": "qa-b", "note": "B 私人測試資料"}


def test_expiry_and_origin_boundaries_keep_private_data_closed(tls_material):
    with fixture_server(tls_material) as (site, tls, elapsed):
        browser = client(tls)
        assert request(browser, site, "/login", {"name": "fake-a", "password": "not-the-password"})[0] == 401
        assert signin(browser, site, "fake-a")[0] == 200
        assert request(browser, site, "/logout", {}, origin="https://unrelated.example")[0] == 403
        assert request(browser, site, "/account")[0] == 200
        elapsed[0] += TTL
        status, _, body = request(browser, site, "/account")
        assert status == 401 and body == {"status": "signed_out"}
