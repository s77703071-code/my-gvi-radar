from time import time
from uuid import UUID
import pytest

from ops.staging_auth_lifecycle import ProbeError
from ops.staging_streamlit_sessions import StagingSessions
from zhengxu.foundation import ServiceReadError

OWNER_A,OWNER_B = (str(UUID(int=i)) for i in (1,2))


def fixture():
    trace,revoked,owners,refresh_tokens=[],set(),{},{}
    controls={"logout_timeout":False,"refresh_owner":None}
    clock=[time()]
    def provider(method,path,key,*,payload=None,token=None,api=False):
        trace.append((method,path))
        assert key=="sb_publishable_fixture"
        if path.endswith("grant_type=password"):
            subject={"a":OWNER_A,"b":OWNER_B}[payload["email"]]
        elif path.endswith("grant_type=refresh_token"):
            old=payload["refresh_token"]
            if old in revoked:
                return 400,{"error_code":"refresh_token_not_found"}
            subject=controls["refresh_owner"] or owners[old]
            revoked.add(old)
        elif path=="/auth/v1/user":
            return 200,{"id":owners[token]}
        elif path=="/auth/v1/logout?scope=local":
            if controls["logout_timeout"]:
                raise ProbeError("synthetic outage")
            revoked.add(token)
            revoked.add(refresh_tokens[token])
            return 204,None
        elif path.endswith("/gvi_read_account_watchlist"):
            assert api and token not in revoked
            return 200,{"revision":2,"codes":["AAA"] if owners[token]==OWNER_A else ["BBB","CCC"]}
        else:
            raise AssertionError("Unexpected call")
        access,refresh=(f"{key}-{len(trace)}" for key in ("access","refresh"))
        owners.update({access:subject,refresh:subject})
        refresh_tokens[access]=refresh
        return 200,{"access_token":access,"refresh_token":refresh,"expires_in":120,
                    "user":{"id":"unused client-supplied metadata"}}
    return StagingSessions("sb_publishable_fixture",(OWNER_A,OWNER_B),transport=provider,clock=lambda:clock[0]),trace,clock,controls


def test_login_refresh_and_revoke_never_cross_accounts():
    broker,t,clock,_=fixture()
    a,b=broker.issue("a","fake",OWNER_A),broker.issue("b","fake",OWNER_B)
    assert a != b and len(a)==43
    assert broker.resolve("invalid") is None
    for token, size in ((a,1),(b,2)):
        account=broker.resolve(token)
        assert broker.read_watchlist_size(account)==size
    old=broker.resolve(a)["access_token"]
    clock[0]+=70
    assert broker.resolve(a)["supabase_user_id"]==OWNER_A
    assert broker.resolve(a)["access_token"]!=old
    assert broker.revoke(a) and broker.resolve(a) is None
    assert broker.resolve(b)["supabase_user_id"]==OWNER_B


def test_wrong_subject_never_issued_and_bad_refresh_fails_closed():
    broker, _, _, controls=fixture()
    with pytest.raises(ProbeError):
        broker.issue("b","fake",OWNER_A)
    a=broker.issue("a","fake",OWNER_A)
    controls["refresh_owner"]=OWNER_B
    with pytest.raises(ServiceReadError):
        broker.resolve(a,force_refresh=True)
    with pytest.raises(ServiceReadError):
        broker.resolve(a)


def test_logout_provider_outage_does_not_restore_local_session():
    broker,_,_,controls=fixture()
    a=broker.issue("a","fake",OWNER_A)
    controls["logout_timeout"]=True
    assert not broker.revoke(a)
    assert broker.resolve(a) is None
    controls["logout_timeout"]=False
    assert broker.revoke(a)
    assert broker.resolve(a) is None


def test_real_tls_and_streamlit_route_for_staging_provider_adapter():
    import shutil
    from ops.run_staging_streamlit_probe import run_proof
    if not shutil.which("openssl"):
        pytest.skip("openssl required to issue a loopback-only TLS certificate")
    pytest.importorskip("websockets.sync.client")
    broker,trace,_,_=fixture()
    a,b=broker.issue("a","fake",OWNER_A),broker.issue("b","fake",OWNER_B)
    run_proof(broker,a,b)
    assert trace.count(("POST","/auth/v1/token?grant_type=refresh_token"))==3
    assert trace.count(("POST","/auth/v1/logout?scope=local"))==1
    assert broker.resolve(a) is None and broker.resolve(b)["supabase_user_id"]==OWNER_B
