"""Keep only research evidence for the selected symbol and account."""

RADAR_HANDOFF_KEY = "workbench_radar_handoff"
INSTITUTIONAL_HANDOFF_KEY = "workbench_institutional_handoff"
HEDGE_HANDOFF_KEY = "workbench_hedge_handoff"
MULTI_SYMBOL_HANDOFF_KEY = "workbench_multi_symbol_handoff"
VALUATION_HANDOFF_KEY = "workbench_valuation_handoff"
WORKBENCH_TAB_KEY = "workbench_active_tab"
RESEARCH_WORKFLOW_TAB = "研究工作流"


def open_research_with_evidence(state, key, scope, evidence):
    for existing in (
        RADAR_HANDOFF_KEY, INSTITUTIONAL_HANDOFF_KEY, HEDGE_HANDOFF_KEY, MULTI_SYMBOL_HANDOFF_KEY, VALUATION_HANDOFF_KEY,
    ):
        bound = state.get(existing)
        if bound and (bound[0] != scope or bound[1].symbol != evidence.symbol):
            state.pop(existing, None)
    state[key] = (scope, evidence)
    state["workbench_research_symbol"] = evidence.symbol
    state["workbench_research_demo"] = False
    state["workbench_research_area"] = "執行研究"
    state[WORKBENCH_TAB_KEY] = RESEARCH_WORKFLOW_TAB
    state["workbench_open"] = True
