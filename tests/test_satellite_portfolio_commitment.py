from dataclasses import replace
from decimal import Decimal
import unittest

from zhengxu.satellite_portfolio_commitment import (
    CommitmentBucket, CommitmentConsent, CommitmentPolicy, NewCommitment,
    PendingReduction, assess_commitment,
)


class SatelliteCommitmentTests(unittest.TestCase):
    policy = CommitmentPolicy(100000, 65000, 20, 10, 20)
    positions = (
        CommitmentBucket("已成交核心", "2330.TW", "core", 60000),
        CommitmentBucket("網格買單待成交", "2207.TW", "core", 0, 4972),
    )

    def test_requests_count_full_new_commitment_and_never_auto_resize(self):
        for amount, total, loss20, loss30 in (
            (5000, 69972, "13994.40", "20991.60"),
            (10000, 74972, "14994.40", "22491.60"),
        ):
            with self.subTest(amount=amount):
                result = assess_commitment(self.policy, self.positions, NewCommitment("1815.TWO", amount))
                self.assertEqual(result.baseline.total, 64972)
                self.assertEqual(result.baseline.loss_30, Decimal("19491.60"))
                self.assertEqual(result.projected.total, total)
                self.assertEqual(result.projected.loss_20, Decimal(loss20))
                self.assertEqual(result.projected.loss_30, Decimal(loss30))
                self.assertEqual(result.projected.pending_buys, 4972 + amount)
                self.assertEqual(result.projected.existing_stock, 60000)
                self.assertFalse(result.executable)
                self.assertEqual(result.status, "blocked")

    def test_no_action_preserves_original_and_pending_release_requires_current_confirmation(self):
        request = NewCommitment("1815.TWO", 5000)
        draft_consent = CommitmentConsent(reductions=(PendingReduction("網格買單待成交", 4972),))
        draft = assess_commitment(self.policy, self.positions, request, consent=draft_consent)
        self.assertFalse(draft.executable)
        self.assertEqual(draft.projected.total, 65000)
        consent = replace(draft_consent, confirmed=True, acknowledged_scenario=draft.scenario_id,
                          acknowledged_projected_loss=draft.projected.loss_30)
        result = assess_commitment(self.policy, self.positions, request, consent=consent)
        self.assertTrue(result.executable)
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(result.projected.existing_stock, 60000)
        self.assertEqual(result.projected.pending_buys, 5000)
        self.assertEqual(self.positions[1].pending_buy, 4972)
        skipped = assess_commitment(self.policy, self.positions, replace(request, amount=0), consent=consent)
        self.assertEqual(skipped.status, "no_action")
        self.assertEqual(skipped.projected, result.baseline)
        self.assertFalse(skipped.executable)
        self.assertFalse(assess_commitment(
            self.policy, self.positions, replace(request, symbol="3293.TWO"), consent=consent,
        ).executable)

    def test_higher_exposure_cap_does_not_implicitly_raise_loss_budget(self):
        request = NewCommitment("1815.TWO", 5000)
        exposure_only = CommitmentConsent(new_exposure_cap=70000)
        draft = assess_commitment(self.policy, self.positions, request, consent=exposure_only)
        confirmed = replace(exposure_only, confirmed=True, acknowledged_scenario=draft.scenario_id,
                            acknowledged_projected_loss=draft.projected.loss_30)
        result = assess_commitment(self.policy, self.positions, request, consent=confirmed)
        self.assertFalse(result.executable)
        self.assertEqual(result.effective_loss_cap_pct, 20)
        self.assertIn("30% 壓力情境下的組合損失超過損失預算。", result.reasons)
        updated = replace(confirmed, new_loss_cap_pct=21)
        self.assertFalse(assess_commitment(self.policy, self.positions, request, consent=updated).executable)
        fresh = assess_commitment(self.policy, self.positions, request, consent=updated)
        reconfirmed = replace(updated, acknowledged_scenario=fresh.scenario_id)
        self.assertTrue(assess_commitment(self.policy, self.positions, request, consent=reconfirmed).executable)
        self.assertEqual((self.policy.exposure_cap, self.policy.loss_cap_pct), (65000, 20))

    def test_cannot_release_filled_amount_and_satellite_limits_apply_to_pending_orders(self):
        rows = (
            CommitmentBucket("已成交", "2330.TW", "core", 50000),
            CommitmentBucket("第一個同標的計畫", "1815.TWO", "satellite", 1000, 2500),
            CommitmentBucket("第二個同標的計畫", "1815.TWO", "satellite", 0, 1500),
            CommitmentBucket("其他衛星", "3293.TWO", "satellite", 0, 4500),
        )
        policy = CommitmentPolicy(100000, 90000, 30, 5, 10)
        request = NewCommitment("1815.TWO", 1000)
        result = assess_commitment(policy, rows, request)
        self.assertIn("至少一檔衛星承諾超過單檔上限。", result.reasons)
        self.assertIn("衛星承諾合計超過總上限。", result.reasons)
        consent = CommitmentConsent(reductions=(PendingReduction("已成交", 1000),))
        draft = assess_commitment(policy, rows, request, consent=consent)
        self.assertIn("撤回必須指定唯一且尚未成交的計畫桶，且不得超過剩餘買入承諾。", draft.reasons)
        self.assertEqual(draft.projected, result.projected)

    def test_exact_stress_boundary_ignores_rounded_display(self):
        policy = CommitmentPolicy(100000, 90000, 20)
        rows = (CommitmentBucket("核心", "2330.TW", "core", "65000.00"),)
        def assess(amount):
            return assess_commitment(policy, rows, NewCommitment("1815.TWO", amount))
        borderline = assess("1666.67")
        self.assertEqual(borderline.projected.loss_30, Decimal("20000.001"))
        self.assertFalse(borderline.executable)
        accepted = assess("1666.66")
        self.assertEqual(accepted.projected.loss_30, Decimal("19999.998"))
        self.assertTrue(accepted.executable)
        self.assertEqual(accepted.status, "within_policy")

    def test_same_total_different_bucket_breaks_previous_confirmation(self):
        request = NewCommitment("1815.TWO", 5000)
        draft_consent = CommitmentConsent(new_exposure_cap=70000, new_loss_cap_pct=21)
        draft = assess_commitment(self.policy, self.positions, request, consent=draft_consent)
        consent = replace(draft_consent, confirmed=True, acknowledged_scenario=draft.scenario_id,
                          acknowledged_projected_loss=draft.projected.loss_30)
        changed = (replace(self.positions[0], name="不同的一筆持倉"), self.positions[1])
        result = assess_commitment(self.policy, changed, request, consent=consent)
        self.assertEqual(result.projected.loss_30, draft.projected.loss_30)
        self.assertFalse(result.executable)
