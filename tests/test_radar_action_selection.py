"""A late action must not route to a previously selected radar result."""
import pandas as pd
from zhengxu.radar_view import radar_action_is_current
from zhengxu.result_layout import COMPACT_RESULTS, FULL_RESULTS


def test_previous_card_action_is_rejected_after_selecting_other_symbol():
    frame = pd.DataFrame({"股票代碼": ["3293.TWO", "2395.TW"]})
    state = {"stock_screen_result": {"generation": 7, "view": frame},
             "stock_screen_results_layout": COMPACT_RESULTS, "stock_screen_result_card:7": 0}
    old_key, new_key = "stock_screen_selected:7:card:3293.TWO", "stock_screen_selected:7:card:2395.TW"
    assert radar_action_is_current(state, old_key, "3293.TWO")
    state["stock_screen_result_card:7"] = 1
    assert not radar_action_is_current(state, old_key, "3293.TWO")
    assert radar_action_is_current(state, new_key, "2395.TW")
    state["stock_screen_result"]["generation"] = 8
    assert not radar_action_is_current(state, new_key, "2395.TW")


def test_full_table_routes_current_row_only_and_rejects_other_layout():
    frame = pd.DataFrame({"股票代碼": ["3293.TWO", "2395.TW"]})
    state = {"stock_screen_result": {"generation": 7, "view": frame},
             "stock_screen_results_layout": FULL_RESULTS,
             "stock_screen_results_table:7": {"selection": {"rows": [1]}}}
    assert radar_action_is_current(state, "stock_screen_selected:7:table:2395.TW", "2395.TW")
    assert not radar_action_is_current(state, "stock_screen_selected:7:table:3293.TWO", "3293.TWO")
    assert not radar_action_is_current(state, "stock_screen_selected:7:card:2395.TW", "2395.TW")
    state["stock_screen_results_table:7"]["selection"]["rows"] = []
    assert not radar_action_is_current(state, "stock_screen_selected:7:table:2395.TW", "2395.TW")
