from unittest import TestCase

from zhengxu.account_watchlist import normalize_codes, read_watchlist, save_watchlist
from zhengxu.foundation import ServiceReadError


class WatchlistContract(TestCase):
    def test_first_login_and_explicit_empty_are_different(self):
        account = {"id": 1}
        rev, codes = read_watchlist(account, rpc=lambda *_: {"revision": 0, "codes": None})
        self.assertEqual(rev, 0)
        self.assertIn("2330.TW", codes)
        self.assertEqual(read_watchlist(account, rpc=lambda *_: {
            "revision": 3, "codes": [""] * 12,
        }), (3, ("",) * 12))

    def test_save_sends_slots_and_expected_revision_not_user_id(self):
        def rpc(account, route, payload):
            self.assertEqual(route, "gvi_save_account_watchlist")
            self.assertEqual(payload, {"p_codes": ["2603.TW"] + [""] * 11, "p_revision": 0})
            return {"status": "saved", "revision": 1}

        self.assertEqual(save_watchlist({"id": 1}, [" 2603.tw "] + [""] * 11, 0, rpc=rpc),
                         (1, ("2603.TW",) + ("",) * 11))

    def test_conflict_and_unverifiable_response_never_claim_success(self):
        codes = [""] * 12
        self.assertIsNone(save_watchlist({}, codes, 4, rpc=lambda *_: {"status": "conflict"}))
        with self.assertRaises(ServiceReadError):
            save_watchlist({}, codes, 4, rpc=lambda *_: {"status": "saved", "revision": 4})

    def test_rejects_invalid_slot_and_wrong_count(self):
        for codes in ([""] * 11, ["ABC,MSFT"] + [""] * 11, ["^" + "A" * 24] + [""] * 11):
            with self.subTest(codes=codes), self.assertRaises(ValueError):
                normalize_codes(codes)
