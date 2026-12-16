"""Regression using TLS, serialized Streamlit deltas and fresh WebSockets, not AppTest."""
from contextlib import contextmanager
from http.cookiejar import CookieJar
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import time
from urllib.request import Request, build_opener, HTTPCookieProcessor, HTTPSHandler

import pytest
from streamlit.proto.BackMsg_pb2 import BackMsg
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().with_name("managed_wss")


@contextmanager
def local_https(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("openssl needed for the isolated HTTPS fixture")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                    "-subj","/CN=127.0.0.1","-addext","subjectAltName=IP:127.0.0.1",
                    "-keyout",str(key),"-out",str(cert)], check=True, capture_output=True)
    tls = ssl.create_default_context(cafile=str(cert))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1",0))
        listener.listen()
        port = listener.getsockname()[1]
        origin = f"https://127.0.0.1:{port}"
        env = {**os.environ, "ZHENGXU_QA_ORIGIN":origin, "STREAMLIT_BROWSER_GATHER_USAGE_STATS":"false",
               "PYTHONPATH":os.pathsep.join(map(str,(ROOT,FIXTURE)))}
        log = tmp_path / "streamlit.log"
        with log.open("wb") as out:
            proc = subprocess.Popen([sys.executable,"-m","uvicorn","asgi_server:app","--fd",str(listener.fileno()),
                                     "--ssl-certfile",str(cert),"--ssl-keyfile",str(key),"--no-access-log"],
                                    env=env, cwd=tmp_path, pass_fds=(listener.fileno(),), stdout=out, stderr=out)
            try:
                for _ in range(80):
                    try:
                        with build_opener(HTTPSHandler(context=tls)).open(origin,timeout=.5):
                            break
                    except OSError:
                        if proc.poll() is not None:
                            pytest.fail(log.read_text()[-3500:])
                        time.sleep(.1)
                else:
                    pytest.fail("isolated HTTPS app did not become ready")
                yield origin,tls
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=6)


class SyntheticBrowser:
    def __init__(self, origin, tls):
        self.origin, self.tls = origin,tls
        self.cookies = CookieJar()
        self.client = build_opener(HTTPSHandler(context=tls),HTTPCookieProcessor(self.cookies))

    def login(self, cohort):
        req = Request(self.origin+"/__qa_login/"+cohort,data=b"",method="POST",headers={"Origin":self.origin})
        with self.client.open(req,timeout=3) as response:
            header = response.headers["Set-Cookie"]
            assert response.status == 200
            assert all(s.lower() in header.lower() for s in ("Secure","HttpOnly","SameSite=strict","Path=/"))
            assert "Domain=" not in header

    def connect(self):
        from websockets.sync.client import connect

        request = Request(self.origin+"/_stcore/stream")
        self.cookies.add_cookie_header(request)
        cookies = list(self.cookies)
        xsrf = next((x.value for x in cookies if x.name == "_streamlit_xsrf"), "qa")
        return connect("wss"+self.origin[5:]+"/_stcore/stream",ssl=self.tls,origin=self.origin,
                       subprotocols=["streamlit",xsrf],additional_headers={"Cookie":request.get_header("Cookie","")},
                       open_timeout=4,close_timeout=.5)


def render(ws, clicked=None):
    rerun=BackMsg()
    rerun.rerun_script.SetInParent()
    if clicked:
        widget=rerun.rerun_script.widget_states.widgets.add()
        widget.id=clicked
        widget.trigger_value=True
    ws.send(rerun.SerializeToString())
    texts, logout=[],None
    for _ in range(140):
        msg=ForwardMsg.FromString(ws.recv(timeout=8))
        if msg.HasField("script_finished"):
            return texts,logout
        if not msg.HasField("delta") or not msg.delta.HasField("new_element"):
            continue
        el=msg.delta.new_element
        kind=el.WhichOneof("type")
        if kind in {"text","markdown","alert"}:
            value=getattr(el,kind)
            texts.append(value.body)
        elif kind=="button" and el.button.label=="登出":
            logout=el.button.id
        elif kind=="exception":
            pytest.fail(el.exception.message)
    pytest.fail("No Streamlit render completion")


def test_fresh_https_websockets_restore_only_own_account_and_logout(tmp_path):
    if os.name != "posix":
        pytest.skip("integration uses a POSIX loopback socket inherited by Uvicorn")
    pytest.importorskip("websockets.sync.client")
    with local_https(tmp_path) as (origin,tls):
        a,b=SyntheticBrowser(origin,tls),SyntheticBrowser(origin,tls)
        for browser, label, owner in ((a,"a",1),(b,"b",2)):
            with browser.connect() as ws:
                assert not any("PRIVATE-QA-" in t for t in render(ws)[0])
            browser.login(label)
            for _ in range(5):
                with browser.connect() as ws:
                    assert [v for v in render(ws)[0] if "PRIVATE-QA-" in v] == [f"PRIVATE-QA-{owner}"]
        with a.connect() as first, a.connect() as second:
            texts, logout=render(first)
            assert "PRIVATE-QA-1" in texts and logout
            assert "PRIVATE-QA-1" in render(second)[0]
            assert not any("PRIVATE-QA-" in v for v in render(first,logout)[0])
            assert not any("PRIVATE-QA-" in v for v in render(second)[0])
        with a.connect() as ws:
            assert not any("PRIVATE-QA-" in v for v in render(ws)[0])
        with b.connect() as ws:
            assert "PRIVATE-QA-2" in render(ws)[0]
        a.login("b")
        with a.connect() as ws:
            assert [v for v in render(ws)[0] if "PRIVATE-QA-" in v] == ["PRIVATE-QA-2"]
