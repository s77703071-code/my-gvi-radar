from unittest.mock import patch

import streamlit as st
from streamlit.testing.v1 import AppTest

from zhengxu import application
from zhengxu.module_registry import (
    BACKTEST, GRID_WORKSPACE, MODULE_GROUPS, PORTFOLIO, RADAR,
    group_display_name, module_display_name,
)

SCRIPT = "from zhengxu.application import run\nrun()"
CHART = "📊 彩色 K 線圖與成交量"
TOP = "📊 當日全市場三大法人佔股本比 Top 10"
INST = "🏦 台股三大法人獨立選股策略"


def test_labels_are_short_but_keep_the_exact_route_and_group_keys():
    assert set((CHART, TOP, INST, RADAR, BACKTEST, PORTFOLIO)) <= set(MODULE_GROUPS)
    assert module_display_name(CHART) == "K線圖"
    assert module_display_name(GRID_WORKSPACE) == "網格"
    assert module_display_name(BACKTEST) == "回測"
    assert module_display_name(RADAR) == "選股雷達"
    assert module_display_name(TOP) == "法人排行"
    assert module_display_name(INST) == "法人選股"
    assert module_display_name(PORTFOLIO) == "投資組合"
    assert group_display_name(MODULE_GROUPS[PORTFOLIO]) == "資產"
    assert module_display_name(None) is None
    assert group_display_name("⚙️ 管理") == "管理"
    assert module_display_name("🛡️ 智慧避險") == "智慧避險"
    assert group_display_name("外掛類別") == "外掛類別"


def test_real_sidebar_buttons_dispatch_original_keys_and_return_to_home(monkeypatch):
    monkeypatch.setenv("GVI_GRID_WORKSPACE", "1")
    monkeypatch.delenv("GVI_GUEST_RESEARCH", raising=False)
    with patch.object(application,"init_db"), patch.object(
        application,"render_account_gate",return_value={"id":17}
    ), patch.object(application,"read_access",return_value={}), patch.object(
        application,"_render_platform_view", side_effect=lambda scope,target,*rest: st.text(target)
    ):
        app = AppTest.from_string(SCRIPT).run()
        assert not app.exception and app.text[0].value == "投資工作台"
        assert {"### 選單","### 顯示設定"} <= {formatted.value for formatted in app.markdown}
        assert {x.label for x in app.get("expander")} >= {"看盤","策略","選股","資產"}
        for label, route in (("K線圖",CHART),("網格",GRID_WORKSPACE),("法人排行",TOP),("投資組合",PORTFOLIO)):
            next(w for w in app.button if w.label==label and w.key.startswith("workbench_menu_")).click().run()
            assert not app.exception and app.text[0].value == route
            assert app.session_state["sidebar_strategy_selector"] == route
            assert app.button(key="workbench_toggle").label == "回首頁"
        app.button(key="workbench_toggle").click().run()
        assert not app.exception and app.text[0].value == "投資工作台"
        assert app.button(key="workbench_toggle").label == "回模組"
