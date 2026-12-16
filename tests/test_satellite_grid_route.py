from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from zhengxu import application, grid_workspace
from zhengxu.module_registry import GRID_PAGE_KEY, GRID_WORKSPACE, module_display_name
from zhengxu.satellite_grid_view import SATELLITE_GRID


def test_satellite_route_is_flagged_and_refuses_nonverified_investment(monkeypatch):
    monkeypatch.setenv("GVI_GRID_WORKSPACE", "1")
    monkeypatch.delenv("GVI_SATELLITE_GRID_RESEARCH", raising=False)
    with patch.object(application, "init_db"), \
         patch.object(application, "render_account_gate", return_value={"id":17}), \
         patch.object(application, "read_access", return_value={}), \
         patch.object(application, "_render_investment_workbench"), \
         patch.object(grid_workspace, "render_analysis"):
        app = AppTest.from_string("from zhengxu.application import run\nrun()").run()
        next(w for w in app.button if w.label == module_display_name(GRID_WORKSPACE)).click().run()
        assert SATELLITE_GRID not in app.radio(key=GRID_PAGE_KEY).options
        monkeypatch.setenv("GVI_SATELLITE_GRID_RESEARCH", "1")
        app.run()
        app.radio(key=GRID_PAGE_KEY).set_value(SATELLITE_GRID).run()
        assert not app.exception and any("資料不足，僅試算" in w.value for w in app.info)
        assert not app.success and not app.table
        marker = next(w for w in app.selectbox if w.label == "研究分類（僅本次登入）")
        marker.set_value("衛星").run()
        assert not app.success and any("資料不足，僅試算" in w.value for w in app.info)
        assert "衛星" in app.session_state["satellite_grid:17:tier_marks"].values()

        app.checkbox(key="satellite_grid:17:demo").check().run()
        assert not app.exception and any("67.90–126.10" in w.value for w in app.caption)
        texts = "\n".join(str(w.value) for w in app.markdown)
        for value in ("4,883.95", "4,943.95", "945.75", "2,127.21", "9,932.80", "9,992.80",
                      "1,920.60", "4,324.26", "64,972.00", "69,972.00", "20,991.60"):
            assert value in texts
        assert any("直接加入未符合" in w.value for w in app.warning)
        assert not any(w.label == "保存本次研究計畫" for w in app.button)

        app.radio(key="satellite_grid:17:candidate").set_value(10_000).run()
        texts = "\n".join(str(w.value) for w in app.markdown)
        assert "74,972.00" in texts and "22,491.60" in texts

        app.radio(key="satellite_grid:17:decision").set_value("挪出既有未成交預留").run()
        app.selectbox(key="satellite_grid:17:reduction").set_value("既有核心第二階段").run()
        consent = next(w for w in app.checkbox if "我已確認" in w.label)
        assert "19,491.60" in consent.label and not consent.value
        consent.check().run()
        assert any("配置規則已通過" in w.value for w in app.info)
        assert not any(w.label == "保存本次研究計畫" for w in app.button)
        app.radio(key="satellite_grid:17:candidate").set_value(5_000).run()
        assert not next(w for w in app.checkbox if "我已確認" in w.label).value
        assert not any("配置規則已通過" in w.value for w in app.info)

        app.radio(key="satellite_grid:17:decision").set_value("明確提高上限").run()
        app.number_input(key="satellite_grid:17:new_exposure").set_value(70_000.).run()
        next(w for w in app.checkbox if "我已確認" in w.label).check().run()
        assert any("方案尚未通過" in w.value for w in app.warning)
        app.number_input(key="satellite_grid:17:new_loss").set_value(21.).run()
        assert not next(w for w in app.checkbox if "我已確認" in w.label).value
        next(w for w in app.checkbox if "我已確認" in w.label).check().run()
        assert any("配置規則已通過" in w.value for w in app.info)
        assert not any(w.label == "保存本次研究計畫" for w in app.button)

        app.radio(key="satellite_grid:17:decision").set_value("不調整").run()
        app.number_input(key="satellite_grid:17:exposure").set_value(100_000.).run()
        app.number_input(key="satellite_grid:17:drawdown").set_value(30.).run()
        app.session_state["satellite_grid:17:positions"] = {
            "edited_rows": {}, "deleted_rows": [],
            "added_rows": [{"計畫":"另檔預留", "代碼":"2395.TW", "分級":"衛星",
                            "已持有市值":0., "未成交買進預留":18000.}],
        }
        app.run()
        assert not app.exception
        # This bucket also exceeds the existing single-name cap; total stays separately blocked.
        assert any("衛星承諾合計超過總上限" in w.value for w in app.warning)
        assert not any(w.label == "保存本次研究計畫" for w in app.button)

        app.selectbox(key="satellite_grid:17:event").set_value("跌破區間下緣").run()
        assert not app.exception and not app.success and not app.table
        assert any("失效" in w.value and "66.00" in w.value for w in app.error)
        app.selectbox(key="satellite_grid:17:event").set_value("收盤站回 MA20").run()
        assert any("可評估升核心" in w.value for w in app.info)
        assert any("不自動恢復" in w.value for w in app.warning)
        assert not any(w.label == "保存本次研究計畫" for w in app.button)


def test_only_server_verified_evidence_can_prepare_current_research_plan():
    from dataclasses import replace
    from decimal import Decimal
    from test_satellite_dated_inputs import _inputs
    # The latest real provider is not wired. Inject a complete upstream fixture
    # into the same renderer, then check a late source failure revokes the plan.
    app = AppTest.from_string("""
import streamlit as st
from zhengxu.satellite_grid_view import render_satellite_grid
render_satellite_grid({"id": 17}, "1815.TWO", source_evidence=st.session_state["evidence"])
""")
    evidence = _inputs()
    app.session_state["evidence"] = replace(evidence, fcf=replace(evidence.fcf, amount=Decimal("32")))
    app.run()
    assert not app.exception
    marker = next(w for w in app.selectbox if w.label == "研究分類（僅本次登入）")
    marker.set_value("衛星").run()
    assert not app.exception
    assert any(w.value.startswith("可執行研究計畫") for w in app.success)
    next(w for w in app.button if w.label == "保存本次研究計畫").click().run()
    assert "satellite_grid:17:saved" in app.session_state
    app.session_state["evidence"] = evidence  # FCF at zero fails the eligibility check.
    app.run()
    assert not app.exception
    assert "satellite_grid:17:saved" not in app.session_state
    assert not any(w.label == "保存本次研究計畫" for w in app.button)


    app.session_state["evidence"] = replace(evidence, fcf=replace(evidence.fcf, amount=Decimal("32")))
    app.run()
    assert any("不自動恢復" in w.value for w in app.warning)
    assert not any(w.label == "保存本次研究計畫" for w in app.button)


def test_logout_removes_satellite_drafts_and_positions():
    app = AppTest.from_string("""
import streamlit as st
from zhengxu.workbench import _logout_account
st.session_state["satellite_grid:17:tier_marks"] = {"1815.TWO": "衛星"}
st.session_state["satellite_grid:17:positions"] = {"symbol": "1815.TWO"}
st.session_state["auth_user"] = {"id": 17}
_logout_account()
st.text(str(sorted(st.session_state.keys())))
""").run()
    assert not app.exception
    assert "satellite_grid" not in app.text[0].value and "auth_user" not in app.text[0].value
