"""Manual, staging-only Auth + real Streamlit HTTPS/WSS acceptance on a trusted computer."""
from contextlib import contextmanager
from getpass import getpass
import logging
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep
from uuid import UUID

from ops import staging_streamlit_sessions as staged
from ops.staging_auth_lifecycle import ProbeError
from zhengxu.foundation import ServiceReadError


@contextmanager
def listener(broker):
    import streamlit as st
    import uvicorn

    if not shutil.which("openssl"):
        raise ProbeError("需要 OpenSSL 產生並驗證本機 TLS 憑證。")
    with TemporaryDirectory() as folder, socket.socket() as sock:
        cert,key=(str(Path(folder)/f) for f in ("tls.crt","tls.key"))
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                        "-subj","/CN=127.0.0.1","-addext","subjectAltName=IP:127.0.0.1",
                        "-keyout",key,"-out",cert],check=True,capture_output=True)
        tls=ssl.create_default_context(cafile=cert)
        sock.bind(("127.0.0.1",0))
        sock.listen()
        port=sock.getsockname()[1]
        staged._operator_probe=broker
        from streamlit import config
        config.set_option("browser.gatherUsageStats", False)
        app=st.App(Path(__file__).with_name("staging_streamlit_probe_gate.py"))
        uv=uvicorn.Server(uvicorn.Config(app,ssl_certfile=cert,ssl_keyfile=key,log_level="critical",access_log=False))
        thread=Thread(target=uv.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            for _ in range(80):
                if uv.started:
                    break
                if not thread.is_alive():
                    raise ProbeError("本機 HTTPS 工作階段無法啟動。")
                sleep(.1)
            else:
                raise ProbeError("本機 HTTPS 工作階段啟動逾時。")
            yield port,tls
        finally:
            uv.should_exit=True
            thread.join(8)
            del staged._operator_probe


def connect(port,tls,handle):
    from websockets.sync.client import connect
    origin=f"https://127.0.0.1:{port}"
    headers={"Cookie":f"{staged.COOKIE}={handle}"} if handle else {}
    return connect(f"wss://127.0.0.1:{port}/_stcore/stream",ssl=tls,origin=origin,
                   additional_headers=headers,subprotocols=["streamlit","qa"],
                   open_timeout=5,close_timeout=1)


def screen(ws,clicked=None):
    from streamlit.proto.BackMsg_pb2 import BackMsg
    from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

    back=BackMsg()
    back.rerun_script.SetInParent()
    if clicked:
        widget=back.rerun_script.widget_states.widgets.add()
        widget.id=clicked
        widget.trigger_value=True
    ws.send(back.SerializeToString())
    own,logout=set(),None
    for _ in range(150):
        msg=ForwardMsg.FromString(ws.recv(timeout=18))
        if msg.HasField("script_finished"):
            return own,logout
        if not msg.HasField("delta") or not msg.delta.HasField("new_element"):
            continue
        el=msg.delta.new_element
        if el.HasField("text") and el.text.body in {"QA-OWNED-1","QA-OWNED-2"}:
            own.add(el.text.body)
        if el.HasField("button") and el.button.label=="登出":
            logout=el.button.id
        if el.HasField("exception"):
            raise ProbeError("Streamlit 讀取失敗。")
    raise ProbeError("Streamlit 畫面未完成。")


def require(condition, message):
    if not condition:
        raise ProbeError(message)


def run_proof(broker,a,b):
    with listener(broker) as (port,tls):
        with connect(port,tls,None) as ws:
            require(not screen(ws)[0],"未登入時不應顯示測試帳號資料。")
        for slot,handle in ((1,a),(2,b)):
            # Force one actual exchange at the staging Auth backend before new WebSockets.
            expected=broker.resolve(handle,force_refresh=True)
            require(expected and expected["id"]==slot,"續期後帳號未通過核對。")
            for _ in range(5):
                with connect(port,tls,handle) as ws:
                    require(screen(ws)[0]=={f"QA-OWNED-{slot}"},"新連線讀取的帳號未通過核對。")
        with connect(port,tls,a) as first, connect(port,tls,a) as other:
            require(screen(other)[0]=={"QA-OWNED-1"},"A 的第二分頁未能讀取 A。")
            own,button=screen(first)
            require(own=={"QA-OWNED-1"} and button,"A 的伺服器登出入口未能核對。")
            require(not screen(first,button)[0],"登出後 A 原頁仍顯示私人區。")
            require(not screen(other)[0],"登出後 A 舊分頁重跑仍顯示私人區。")
        require(broker.revoke(a),"隔離 Auth 未確認 A 的舊續期權杖已失效。")
        with connect(port,tls,a) as ws:
            require(not screen(ws)[0],"登出後 A 新連線仍顯示私人區。")
        with connect(port,tls,b) as ws:
            require(screen(ws)[0]=={"QA-OWNED-2"},"A 登出影響 B。")


def main():
    if not sys.stdin.isatty():
        print("只接受互動式終端。不從命令列、環境變數或管道讀取憑證。")
        return 2
    print("只限既有正序隔離 A/B 測試帳號；請勿輸入真實投資帳號。")
    if input("確認後輸入 STAGING：").strip()!="STAGING":
        return 2
    handles=[]
    failed=False
    try:
        key=getpass("隔離 Supabase publishable key：").strip()
        subjects=tuple(str(UUID(getpass(f"{label} Auth UUID：").strip())) for label in ("A","B"))
        broker=staged.StagingSessions(key,subjects)
        for label,owner in zip(("A","B"),subjects):
            email=getpass(f"{label} 測試 Email：").strip()
            password=getpass(f"{label} 測試密碼：")
            try:
                handles.append(broker.issue(email,password,owner))
            finally:
                del password
        run_proof(broker,*handles)
    except (EOFError,KeyboardInterrupt):
        failed=True
        print("驗收已停止。")
    except ProbeError as error:
        failed=True
        print("未通過："+str(error))
    except (ValueError,OSError,ServiceReadError,subprocess.SubprocessError):
        failed=True
        print("未通過：隔離登入、續期、連線或撤銷未取得完整證據。")
    except Exception:
        failed=True
        print("未通過：驗收工具未取得可核對的結果。")
    finally:
        for handle in handles:
            if not broker.revoke(handle):
                failed=True
                print("未取得隔離 Auth 撤銷確認；不得把結果標記通過。")
    if not failed:
        print("A/B 續期、各 5 次同源連線、私人資料讀取與登出隔離通過。尚未驗手機或託管站。")
    return int(failed)


if __name__=="__main__":
    logging.getLogger("streamlit.runtime").setLevel(logging.ERROR)
    raise SystemExit(main())
