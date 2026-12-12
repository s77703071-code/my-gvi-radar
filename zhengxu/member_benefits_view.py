"""Show member points, credits, membership and virtual principal separately."""

import streamlit as st

from .foundation import ServiceReadError, failure_message
from .simulation_api import request_simulation_rpc


BENEFIT_LABELS = {
    "points": "點數", "membership_days": "會員天數", "ai_credits": "AI 額度",
    "research_credits": "研究額度", "paper_capital": "永久虛擬本金", "event_access": "活動資格",
}
POINT_LABELS = {"earned": "取得", "redeemed": "兌換", "deducted": "扣除",
                "expired": "到期", "adjusted": "調整", "revoked": "撤銷"}


def render_member_benefits(account):
    st.title("會員權益")
    try:
        data = request_simulation_rpc(account, "gvi_my_member_benefits", {})
        if not isinstance(data, dict) or not isinstance(data.get("recent_grants"), list):
            raise ServiceReadError()
    except (ServiceReadError, RuntimeError) as error:
        st.warning(failure_message(error, "目前無法讀取會員權益。"))
        return
    points, membership, capital = st.columns(3)
    points.metric("可用點數", data["points"])
    membership.metric("會員效期", data["membership_until"] or "未取得")
    capital.metric("累計虛擬本金獎勵（TWD）", data["paper_capital_awards"])
    model, research = st.columns(2)
    model.metric("已發放 AI 額度", data["ai_credits"])
    research.metric("已發放研究額度", data["research_credits"])
    awards, points_log = st.tabs(("權益發放", "點數明細"))
    with awards:
        if not data["recent_grants"]:
            st.info("目前沒有獎勵紀錄。")
        else:
            st.dataframe([{
                "權益": BENEFIT_LABELS.get(item["kind"], item["kind"]), "數量": item["amount"],
                "發放時間": item["granted_at"], "來源": {"competition": "競賽"}.get(item["source_kind"], item["source_kind"]),
                "來源識別": item["source_id"], "規則版本": item["rule_version"], "活動識別": item["target_event"],
            } for item in data["recent_grants"]], hide_index=True, width="stretch")
    with points_log:
        history = data.get("point_history") or []
        if not history:
            st.info("目前沒有點數異動。")
        else:
            st.dataframe([{
                "類型": POINT_LABELS[item["category"]], "點數變動": item["delta"],
                "記錄時間": item["recorded_at"], "效期": item["expires_at"],
                "識別": item["operation_id"],
            } for item in history], hide_index=True, width="stretch")
