from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from zhengxu import application, grid_workspace
from zhengxu.module_registry import GRID_PAGE_KEY, GRID_WORKSPACE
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
        next(w for w in app.button if w.label == GRID_WORKSPACE).click().run()
        assert SATELLITE_GRID not in app.radio(key=GRID_PAGE_KEY).options
        monkeypatch.setenv("GVI_SATELLITE_GRID_RESEARCH", "1")
        app.run()
        app.radio(key=GRID_PAGE_KEY).set_value(SATELLITE_GRID).run()
        assert not app.exception and any("資料不足，僅觀察" in w.value for w in app.info)
        assert not app.success and not app.table
        app.checkbox(key="satellite_grid:17:demo").check().run()
        assert not app.exception and any("67.90–126.10" in w.value for w in app.caption)
        assert any("最多 10 股" in w.value for w in app.success), [w.value for w in app.success + app.warning]
        assert any("歸零" in w.value for w in app.markdown)
        app.selectbox(key="satellite_grid:17:event").set_value("跌破區間下緣").run()
        assert not app.exception and not app.success
        assert any("失效" in w.value and "66.00" in w.value for w in app.error)
        app.selectbox(key="satellite_grid:17:event").set_value("缺 ROE 與籌碼").run()
        assert not app.exception and not app.success
        assert any("僅觀察" in w.value for w in app.warning)
        app.selectbox(key="satellite_grid:17:event").set_value("法人連續賣超").run()
        assert not app.exception and not app.success
        assert any("失效" in w.value and "連續 3" in w.value for w in app.error)
        app.selectbox(key="satellite_grid:17:event").set_value("自由現金流轉負").run()
        assert not app.exception and not app.success
        assert any("失效" in w.value and "基本面惡化" in w.value for w in app.error)
        app.selectbox(key="satellite_grid:17:event").set_value("收盤站回 MA20").run()
        assert any("可評估升核心" in w.value for w in app.info)
        assert app.selectbox(key="satellite_grid:17:tier").value == "衛星"
        app.selectbox(key="satellite_grid:17:event").set_value("條件正常").run()
        app.number_input(key="satellite_grid:17:all").set_value(5.).run()
        # Populate the actual Data Editor state with a simulated existing holding.
        app.session_state["satellite_grid:17:positions"] = {
            "edited_rows": {}, "deleted_rows": [],
            "added_rows": [{"代碼": "2395.TW", "分級": "衛星", "市值（新台幣）": 4_990.}],
        }
        app.run()
        assert not app.exception and not app.success
        assert any("不足以容納一股" in w.value for w in app.warning)
