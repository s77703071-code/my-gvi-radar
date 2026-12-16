from streamlit.testing.v1 import AppTest


def test_preferences_survive_page_and_symbol_switches():
    app = AppTest.from_string("""
from unittest.mock import patch
import streamlit as st
from zhengxu.grid_view import render_grid
from zhengxu.fixed_grid_view import render_fixed_grid
from zhengxu.fixed_grid_study import GridPlan
from zhengxu.module_registry import FIXED_GRID_PLAN_KEY

page = st.radio("page", ["plan", "other", "fixed"])
symbol = st.radio("symbol", ["AAPL", "NVDA"])
if page == "plan":
    with patch("zhengxu.grid_view.fetch_grid_daily_history",return_value=None), patch(
        "zhengxu.grid_view.recommend_dynamic_grid",return_value=(80.0,120.0,10,"test")
    ):
        render_grid(100,symbol)
if page == "fixed":
    st.session_state.setdefault(FIXED_GRID_PLAN_KEY,{})[symbol] = GridPlan(symbol,75.0,120.0,10,100000,50,1)
    render_fixed_grid(symbol)
""").run()
    assert any(item.value == "本檔建議預設理由：test" for item in app.info)
    lower = "grid_widget:AAPL:lower"
    app.number_input(key=lower).set_value(77.0).run()
    app.radio[0].set_value("other").run()
    app.radio[0].set_value("plan").run()
    assert app.number_input(key=lower).value == 77.0
    app.radio[1].set_value("NVDA").run()
    assert app.number_input(key="grid_widget:NVDA:lower").value == 80.0
    app.radio[1].set_value("AAPL").run()
    assert app.number_input(key=lower).value == 77.0
    app.radio[0].set_value("fixed").run()
    assert [widget.value for widget in app.number_input] == [0.1425, 0.3, 0.05]
    app.number_input(key="grid_fixed_cost_widget_0").set_value(0.12).run()
    app.radio[0].set_value("other").run()
    app.radio[1].set_value("NVDA").run()
    app.radio[0].set_value("fixed").run()
    assert [widget.value for widget in app.number_input] == [0.12, 0.3, 0.05]
    assert not app.exception
