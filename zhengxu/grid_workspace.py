"""One strategy workspace that dispatches to the existing grid engines."""

import streamlit as st

from .administration import _require_dual_grid_access
from .foundation import feature_enabled
from .fixed_grid_view import render_fixed_grid
from .hedge_grid_view import render_hedge_grid
from .grid_trade_records import LABEL as GRID_RECORDS, grid_record_scope, render_grid_trade_records
from .module_registry import DUAL_GRID_MODULE, FIXED_GRID_PAGE, GRID_COMPARE, GRID_GENERATOR, GRID_PAGE_KEY, GRID_PAGES, GRID_WORKSPACE, module_display_name
from .panel import render_analysis
from .satellite_grid_view import SATELLITE_FLAG, SATELLITE_GRID, render_satellite_grid
from .workbench import _render_hedge_workspace, read_grid_research_portfolio


LABELS = {GRID_GENERATOR:"參數生成",GRID_COMPARE:"傳統網格與比較",DUAL_GRID_MODULE:"智慧型雙策略"}
JOINT_STUDY = "網格與避險回測"
HEDGE_GRID = "對沖網格研究"
LABELS[HEDGE_GRID] = "對沖網格"


def render_grid_workspace(account, selected_stock, explanation_style):
    st.title(module_display_name(GRID_WORKSPACE))
    choices = (*GRID_PAGES,FIXED_GRID_PAGE)
    if feature_enabled("GVI_HEDGE_STUDY"):
        choices = (*choices,JOINT_STUDY)
    if feature_enabled("GVI_HEDGE_GRID"):
        choices = (*choices,HEDGE_GRID)
    if feature_enabled(SATELLITE_FLAG):
        choices = (*choices, SATELLITE_GRID)
    if grid_record_scope(account):
        choices = (*choices, GRID_RECORDS)
    if st.session_state.get(GRID_PAGE_KEY) not in choices:
        st.session_state.pop(GRID_PAGE_KEY,None)
    page = st.radio("網格工具",choices,horizontal=True,key=GRID_PAGE_KEY,
                    format_func=lambda name: LABELS.get(name,name))
    if page in (DUAL_GRID_MODULE,JOINT_STUDY,HEDGE_GRID):
        _require_dual_grid_access(account, required=page == HEDGE_GRID)
    if page == HEDGE_GRID:
        render_hedge_grid(account, selected_stock, read_ledger=lambda: read_grid_research_portfolio(account))
        return
    if page == JOINT_STUDY:
        _render_hedge_workspace(account,grid=True,default_stock=selected_stock)
        return
    if page == SATELLITE_GRID:
        render_satellite_grid(account, selected_stock)
        return
    if page == GRID_RECORDS:
        render_grid_trade_records(account, selected_stock)
        return
    if page == FIXED_GRID_PAGE:
        render_fixed_grid(selected_stock)
        return
    render_analysis(account,selected_stock,page,explanation_style,show_title=False)
