from decimal import Decimal, localcontext
import unittest

from zhengxu.satellite_grid_commitment import plan_grid_commitment


D = Decimal
LEVELS = ("67.90", "82.45", "97", "111.55", "126.10")


class GridCommitmentTests(unittest.TestCase):
    def test_exact_user_cases_before_fees_and_full_reservation_after_fees(self):
        cases = (
            (5000, [25, 15, 18], ["2425", "1236.75", "1222.20"], 58, "4883.95",
             "945.75", "2127.21", "4943.95", "1005.75", "2187.21"),
            (10000, [51, 30, 37], ["4947", "2473.50", "2512.30"], 118, "9932.80",
             "1920.60", "4324.26", "9992.80", "1980.60", "4384.26"),
        )
        for budget, qty, amounts, shares, total, lower, shocked, gross, lower_fee, shocked_fee in cases:
            with self.subTest(budget=budget), localcontext() as ctx:
                ctx.prec = 42
                got = plan_grid_commitment("97", LEVELS, budget, planned_shares=tuple(qty))
                self.assertEqual([order.price for order in got.orders], list(map(D, ("97","82.45","67.90"))))
                self.assertEqual([order.shares for order in got.orders], qty)
                self.assertEqual([order.notional for order in got.orders], list(map(D, amounts)))
                self.assertEqual([order.buy_commission for order in got.orders], [D(20)]*3)
                self.assertEqual(got.quantity_basis, "supplied")
                self.assertEqual(got.total_shares, shares)
                self.assertEqual(got.total_notional, D(total))
                self.assertEqual(got.average_price, D(total) / shares)
                self.assertEqual(got.total_buy_commission, D(60))
                self.assertEqual(got.total_gross, D(gross))
                self.assertFalse(got.budget_exceeded)
                self.assertEqual(got.lower_loss, D(lower))
                self.assertEqual(got.shocked_price, D("47.53"))
                self.assertEqual(got.shocked_loss, D(shocked))
                self.assertEqual(got.funded_lower_loss, D(lower_fee))
                self.assertEqual(got.funded_shocked_loss, D(shocked_fee))

    def test_gross_overage_does_not_silently_mutate_quantities(self):
        got = plan_grid_commitment(97, LEVELS, 10000, min_commission=30, planned_shares=(51,30,37))
        self.assertEqual([order.shares for order in got.orders], [51,30,37])
        self.assertEqual(got.total_gross, D("10022.80"))
        self.assertEqual(got.budget_overage, D("22.80"))
        self.assertTrue(got.budget_exceeded)

    def test_default_budget_floor_is_not_disguised_as_the_10k_supplied_plan(self):
        low = plan_grid_commitment(97, LEVELS, 5000)
        high = plan_grid_commitment(97, LEVELS, 10000)
        self.assertEqual([order.shares for order in low.orders], [25,15,18])
        self.assertEqual([order.shares for order in high.orders], [51,30,36])
        self.assertEqual(high.quantity_basis, "nominal_floor")
        for shares in ((51,30), (51,30,37.5), (51,30,True), (51,30,-1)):
            with self.assertRaises(ValueError):
                plan_grid_commitment(97, LEVELS, 10000, planned_shares=shares)

    def test_rate_dominates_minimum_and_rounds_up_per_order(self):
        got = plan_grid_commitment("97", LEVELS, 50000)
        self.assertEqual([order.shares for order in got.orders], [257,151,184])
        self.assertEqual([order.buy_commission for order in got.orders], [D("35.53"), D("20.00"), D("20.00")])
        self.assertEqual(got.total_buy_commission, D("75.53"))

    def test_all_zero_or_exact_division_neither_fabricates_orders_nor_fees(self):
        got = plan_grid_commitment(97, LEVELS, 1)
        self.assertEqual(got.orders, ())
        self.assertIsNone(got.average_price)
        self.assertEqual(got.total_gross, 0)
        self.assertEqual(got.unfunded_levels, tuple(map(D, ("97","82.45","67.90"))))
        exact = plan_grid_commitment(10, (1,2,3,10,20), 6, initial_pct=0, min_commission=0)
        self.assertEqual([(order.price, order.shares) for order in exact.orders], [(D(2),1),(D(1),2)])

    def test_problematic_inputs_raise_and_full_shock_factor_is_supported(self):
        for levels in (("67","67","97","111"), ("67","97","82","111"), ("97","111","126")):
            with self.assertRaises(ValueError):
                plan_grid_commitment(97, levels, 5000)
        for override in ({"initial_pct": 101}, {"min_commission": True}, {"commission_rate_pct": "nan"},
                         {"lower_shock_factor": "1.1"}):
            with self.assertRaises(ValueError):
                plan_grid_commitment(97, LEVELS, 5000, **override)
        zero = plan_grid_commitment(97, LEVELS, 5000, lower_shock_factor=0)
        self.assertEqual(zero.shocked_loss, zero.total_notional)
        self.assertEqual(zero.funded_shocked_loss, zero.total_gross)
