"""Public module manifest and super-admin mutation, independently verified by the database."""
import re
from uuid import uuid4

import requests
import streamlit as st

from .accounts import _dual_grid_public_api_key, _supabase_auth_config
from .foundation import ServiceReadError
from .simulation_api import request_simulation_rpc

GUEST_MODULES = {"market":"公開行情／K 線", "screen":"基本選股", "backtest":"限量策略回測"}


def read_guest_modes():
    # No session token, account id or shared service-role key is ever used for this public manifest.
    try:
        url,key = _supabase_auth_config()
        project=re.fullmatch(r"https://([a-z0-9]+)\.supabase\.co",url)
        if project is None or not _dual_grid_public_api_key(key,project.group(1)):
            return frozenset()
        response=requests.get(url+"/rest/v1/rpc/gvi_guest_module_modes",headers={"apikey":key},
                              timeout=(2,3),allow_redirects=False)
        if response.status_code != 200:
            return frozenset()
        modes=response.json()
    except (requests.RequestException,ValueError,RuntimeError,TypeError):
        return frozenset()
    if not isinstance(modes,dict):
        return frozenset()
    return frozenset(code for code in GUEST_MODULES if modes.get(code) is True)


def render_guest_policy(account, data):
    if not isinstance(data.get("global"),dict) or data.get("mfa") is not True:
        return
    with st.expander("公開工具：逐一設定免登入或必須登入"):
        st.caption("只開放各模組的公開唯讀版本；自選股、持倉、AI、保存及管理操作仍需登入或相應授權。無法讀取設定時，公開入口一律關閉。")
        current=read_guest_modes()
        with st.form("guest_policy_change"):
            module=st.selectbox("公開工具",tuple(GUEST_MODULES),format_func=GUEST_MODULES.get)
            mode=st.radio("使用對象", (False,True), format_func=lambda v:"免登入" if v else "必須登入")
            explanation=st.text_area("變更原因",max_chars=500)
            confirm=st.checkbox("確認只變更所選模組的訪客權限")
            apply=st.form_submit_button("保存訪客設定")
        st.caption("目前免登入：" + ("、".join(GUEST_MODULES[m] for m in GUEST_MODULES if m in current) or "無"))
        if apply and (not confirm or not explanation.strip()):
            st.warning("請填寫原因並確認影響範圍。")
        elif apply:
            request_id=str(uuid4())
            try:
                ack=request_simulation_rpc(account,"gvi_set_guest_module_mode",{
                    "p_operation":request_id,"p_module":module,"p_guest":mode,"p_reason":explanation.strip(),
                })
            except (ValueError,ServiceReadError,RuntimeError):
                ack=None
            if ack == {"accepted":True,"operation":request_id}:
                st.success("後端已保存訪客權限。")
            else:
                st.error("未確認變更。請核對超級管理員身分、雙重驗證與部署狀態後重試。")
