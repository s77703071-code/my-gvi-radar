"""Member catalog, serial redemption and Super Admin program controls."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pandas as pd
import streamlit as st

from .competition_admin_view import _local_datetime, benefit_entries
from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .member_benefits_view import BENEFIT_LABELS
from .official_close import TAIPEI
from .simulation_api import request_simulation_rpc


STATE_KEY = "workbench_member_store"
STATUS = {"active": "啟用", "paused": "停用", "revoked": "已撤銷"}


def _send(state, account, field, procedure):
    try:
        result = request_simulation_rpc(account, procedure, state[field])
        if not isinstance(result, dict) or not isinstance(result.get("id"), str):
            raise ServiceReadError()
    except ValueError as error:
        state[field] = None
        state["note"] = ("warning", str(error))
    except (ServiceReadError, RuntimeError) as error:
        state["note"] = ("warning", failure_message(error, "目前無法確認結果，重試會使用原交易識別。"))
    else:
        state[field] = None
        if field == "redemption":
            state["voucher_input"] += 1
            state["note"] = ("success", f"已完成兌換 · {result['title']}")
        elif result.get("code"):
            state["issued_code"] = result["code"]
            state["note"] = ("success", "序號已建立。請記下明文，畫面重新整理後將不再顯示。")
        elif result.get("created") is False:
            state["note"] = ("warning", "已有相同發布。序號只於首次回覆提供，可停用原序號後重發。")
        else:
            state["note"] = ("success", "商城品項已發布。")
    st.rerun()


def _member_catalog(account, state, data):
    if state["redemption"]:
        st.warning("有一筆兌換等待確認。")
        if st.button("重試相同兌換"):
            _send(state, account, "redemption", "gvi_redeem_member_store")
        return
    tabs = st.tabs(("點數與免費活動", "序號兌換", "我的兌換明細"))
    with tabs[0]:
        catalog = {item["id"]: item for item in data["catalog"]}
        if not catalog:
            st.info("目前沒有可兌換品項。")
        else:
            item_id = st.selectbox("品項", tuple(catalog),
                                   format_func=lambda key: f"{catalog[key]['title']} · {catalog[key]['price_points']} 點",
                                   key="workbench_store_catalog_item")
            item = catalog[item_id]
            st.caption(f"規則版本 {item['rule_version']} · {item['price_points']} 點")
            if item["expires_at"]:
                st.caption(f"開放至 {item['expires_at']}")
            st.dataframe([{
                "權益": BENEFIT_LABELS[benefit["kind"]], "數量": str(benefit["amount"]),
            } for benefit in item["benefits"]], hide_index=True, width="stretch")
            if not item["eligible"]:
                st.info("此品項須具備指定活動資格。")
            elif item["already_claimed"]:
                st.info("你已領取這項免費活動。")
            elif st.button("確認兌換品項"):
                state["redemption"] = {"p_program": item_id, "p_code": None, "p_operation": str(uuid4())}
                _send(state, account, "redemption", "gvi_redeem_member_store")
    with tabs[1]:
        with st.form("workbench_store_voucher_redeem"):
            code = st.text_input("序號", type="password", max_chars=90,
                                 key=f"workbench_store_voucher_{state['voucher_input']}")
            submitted = st.form_submit_button("兌換序號")
        if submitted:
            if not code.strip():
                st.warning("請填寫序號。")
            else:
                state["redemption"] = {"p_program": None, "p_code": code.strip(), "p_operation": str(uuid4())}
                _send(state, account, "redemption", "gvi_redeem_member_store")
    with tabs[2]:
        if not data["recent_redemptions"]:
            st.info("目前沒有兌換紀錄。")
        else:
            st.dataframe([{"品項": item["title"], "點數": item["price_points"],
                          "兌換時間": item["redeemed_at"], "識別": item["id"]}
                          for item in data["recent_redemptions"]], hide_index=True, width="stretch")


def _publish_program(account, state):
    kind = st.radio("發布類型", ("catalog", "voucher"),
                    format_func={"catalog": "商城品項", "voucher": "序號"}.get, horizontal=True)
    today = datetime.now(TAIPEI).date()
    with st.form(f"workbench_publish_store_{kind}"):
        title_col, version_col = st.columns(2)
        title = title_col.text_input("名稱", max_chars=100)
        version = version_col.text_input("規則版本", max_chars=80)
        begins = _local_datetime("生效", today)
        has_expiry = kind == "voucher" or st.checkbox("設定到期日")
        expiry = _local_datetime("到期", today + timedelta(days=7))
        price = st.number_input("所需點數", min_value=0, value=None, step=1) if kind == "catalog" else None
        max_uses = designated = None
        if kind == "voucher":
            limit_col, owner_col = st.columns(2)
            max_uses = limit_col.number_input("全體使用上限", min_value=1, value=None, step=1)
            designated = owner_col.text_input("指定會員識別（選填）", max_chars=36)
        access = st.text_input("必須具備的活動資格識別（選填）", max_chars=36)
        options = tuple(kind_key for kind_key in BENEFIT_LABELS if kind != "catalog" or kind_key != "points")
        batch = pd.DataFrame({"kind": pd.Series(dtype="str"), "amount": pd.Series(dtype="float64"),
                              "event_id": pd.Series(dtype="str"), "expiry_days": pd.Series(dtype="Int64")})
        rows = st.data_editor(batch, num_rows="dynamic", hide_index=True, column_config={
            "kind": st.column_config.SelectboxColumn("權益類型", options=options, required=True),
            "amount": st.column_config.NumberColumn("數量", min_value=0.01, required=True),
            "event_id": st.column_config.TextColumn("活動識別（活動資格適用）"),
            "expiry_days": st.column_config.NumberColumn("點數有效天數", min_value=1, step=1),
        }, key=f"workbench_store_perks_{kind}")
        st.caption("權益類型 " + "、".join(f"{key}（{BENEFIT_LABELS[key]}）" for key in options))
        submitted = st.form_submit_button("確認發布")
    if not submitted:
        return
    try:
        if not title.strip() or not version.strip() or (price is None and max_uses is None):
            raise ValueError("請填寫名稱、規則版本及點數或使用上限。")
        perks = benefit_entries(rows)
        config = {"kind":kind, "title":title.strip(), "rule_version":version.strip(), "starts_at":begins,
                  "expires_at":expiry if has_expiry else None, "price_points":price, "max_uses":max_uses,
                  "designated_user":str(UUID(designated.strip())) if designated and designated.strip() else None,
                  "required_event":str(UUID(access.strip())) if access.strip() else None, "benefits":perks}
    except ValueError as error:
        st.warning(str(error))
        return
    state["publication"] = {"p_id":str(uuid4()),"p_config":config}
    _send(state, account, "publication", "gvi_publish_member_store_item")


def _manage_programs(account, state):
    view, add = st.tabs(("已發布品項", "新增品項"))
    with view:
        try:
            data = request_simulation_rpc(account, "gvi_member_store_admin", {})
            if not isinstance(data, list):
                raise ServiceReadError()
        except (ServiceReadError, RuntimeError) as error:
            st.warning(failure_message(error, "目前無法讀取管理品項。"))
        else:
            if not data:
                st.info("尚無已發布品項。")
            else:
                programs = {item["id"]: item for item in data}
                key = st.selectbox("管理品項", tuple(programs),
                                   format_func=lambda key: f"{programs[key]['title']} · {STATUS[programs[key]['state']]}")
                selected = programs[key]
                st.caption(f"識別 {key} · 已使用 {selected['uses']} 次 · 版本 {selected['rule_version']}")
                if selected["state"] != "revoked":
                    status = st.selectbox("下一個狀態", tuple(STATUS), index=None, format_func=STATUS.get)
                    if status and st.button("確認變更品項狀態"):
                        try:
                            result = request_simulation_rpc(account, "gvi_set_member_store_state",
                                                            {"p_id":key,"p_state":status})
                            if result != status:
                                raise ServiceReadError()
                        except (ValueError, ServiceReadError, RuntimeError) as error:
                            st.warning(failure_message(error, "目前無法核對品項狀態。"))
                        else:
                            st.rerun()
    with add:
        if state["publication"]:
            if st.button("重試相同發布"):
                _send(state, account, "publication", "gvi_publish_member_store_item")
        else:
            _publish_program(account, state)


def render_member_store(account):
    st.title("會員商城")
    st.caption("目前提供點數兌換、免費活動與序號。")
    owner = AccountScope.from_session(account)
    state = st.session_state.get(STATE_KEY)
    if state is None or state["owner"] != owner:
        state = {"owner":owner,"redemption":None,"publication":None,"voucher_input":0}
        st.session_state[STATE_KEY] = state
    note = state.pop("note", None)
    if note:
        (st.success if note[0] == "success" else st.warning)(note[1])
    shown = state.pop("issued_code", None)
    if shown:
        st.code(shown, language=None)
    admin = False
    if feature_enabled("GVI_MEMBER_STORE_ADMIN"):
        try:
            admin = request_simulation_rpc(account, "gvi_can_publish_competition", {}) is True
        except (ServiceReadError, RuntimeError):
            # An unavailable optional admin check never grants management access
            # or blocks the independently authorized member catalog.
            pass
    if admin and st.radio("商城工作區", ("會員商城", "管理商城"), horizontal=True) == "管理商城":
        _manage_programs(account, state)
        return
    try:
        data = request_simulation_rpc(account, "gvi_member_store", {})
        if not isinstance(data, dict) or not isinstance(data.get("catalog"), list):
            raise ServiceReadError()
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法讀取會員商城。"))
        return
    _member_catalog(account, state, data)
