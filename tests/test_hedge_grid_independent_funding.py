"""Lock paired allocation comparisons and historical snapshot compatibility."""

from dataclasses import replace
from decimal import Decimal
import unittest

from zhengxu.fixed_grid_study import GridPlan
from zhengxu.grid_market_regime import classify_grid_market
from zhengxu.hedge_grid_comparison import compare_hedge_grid, comparison_metrics
from zhengxu.hedge_grid_evidence import capture_hedge_grid, replay_hedge_grid_archive
from zhengxu.hedge_grid_study import STRATEGIES
from test_hedge_grid_event_alignment import HEDGE, POLICY, study, vendor_frame

COSTS = (0.1425,0.3,0.05)


def comparison(hedge_plan):
    history = study(vendor_frame())
    grid = GridPlan(history.primary,1,2,7,100000,50,2)
    hedge = history.histories[history.hedge]
    result = compare_hedge_grid(history.histories[history.primary],hedge["Close"],grid,hedge_plan,COSTS,
                               extra_mode=hedge_plan.mode,market_close=history.market,
                               hedge_distributions=hedge["Dividends"],hedge_symbol=history.hedge)
    return history,grid,result


class HedgeGridFundingTest(unittest.TestCase):
    def test_reserve_change_alone_keeps_baselines_and_costs_identical(self):
        plan = replace(HEDGE,primary_budget=70000)
        _,_,twenty = comparison(plan)
        _,_,thirty = comparison(replace(plan,reserve=30000))
        self.assertEqual(twenty.initial_capital,thirty.initial_capital)
        self.assertEqual(twenty.primary_budget,thirty.primary_budget)
        for name in ("buy_hold","traditional_grid","dual_grid"):
            a = next(path for path in twenty.paths if path.strategy==name)
            b = next(path for path in thirty.paths if path.strategy==name)
            self.assertEqual(a,b)
            self.assertEqual(comparison_metrics(twenty,a),comparison_metrics(thirty,b))
        self.assertNotEqual(twenty.paths[3].equity,thirty.paths[3].equity)
        self.assertEqual(twenty.initial_capital-twenty.primary_budget-twenty.hedge_budget,Decimal(10000))
        self.assertEqual(thirty.initial_capital-thirty.primary_budget-thirty.hedge_budget,Decimal(0))

    def test_zero_reserve_hedged_lines_match_unhedged_dual_grid(self):
        _,_,comparison_result = comparison(replace(HEDGE,primary_budget=70000,reserve=0))
        dual = next(path for path in comparison_result.paths if path.strategy=="dual_grid")
        for path in comparison_result.paths[3:]:
            self.assertEqual(path.equity,dual.equity)
            self.assertEqual(path.fills,dual.fills)
            self.assertEqual(comparison_metrics(comparison_result,path),comparison_metrics(comparison_result,dual))
        with self.assertRaisesRegex(ValueError,"不得超過共同研究本金"):
            comparison(replace(HEDGE,primary_budget=90000))
        with self.assertRaisesRegex(ValueError,"大於零"):
            comparison(replace(HEDGE,reserve=0))

    def test_versioned_replays_preserve_both_old_and_new_funding_models(self):
        for plan in (HEDGE,replace(HEDGE,primary_budget=70000,reserve=20000)):
            history,grid,result = comparison(plan)
            market = classify_grid_market(history.market,POLICY)
            archive = capture_hedge_grid(history,result,market,grid,plan,COSTS,POLICY,None,STRATEGIES).archive
            self.assertEqual("primary_budget" in archive["input"]["hedge_plan"],plan.primary_budget is not None)
            self.assertEqual("funding_model" in archive["input"]["versions"],plan.primary_budget is not None)
            self.assertEqual("funding" in archive["result"],plan.primary_budget is not None)
            replay, matches = replay_hedge_grid_archive(archive)
            self.assertTrue(matches)
            self.assertEqual(replay.paths,result.paths)


if __name__ == "__main__":
    unittest.main()
