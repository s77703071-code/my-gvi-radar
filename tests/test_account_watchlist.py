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


_WATCHLIST_UI = '''
from unittest.mock import patch
import streamlit as st
from zhengxu import account_watchlist as watch
from zhengxu.foundation import AccountScope

account = {"id": 1, "supabase_user_id": "00000000-0000-0000-0000-000000000001"}
st.session_state.setdefault("trader_watchlist_cloud_state", {
    "owner": AccountScope.from_session(account), "revision": 3,
    "saved": ("2330.TW",) + ("",) * 11, "notice": "",
})
st.session_state.setdefault("test_draft", ["2330.TW"] + [""] * 11)
st.session_state.setdefault("test_saves", [])
def save(account, codes, rev):
    st.session_state["test_saves"].append((tuple(codes),rev))
    return rev + 1, tuple(codes)
with patch.object(watch, "feature_enabled", return_value=True), patch.object(watch, "save_watchlist", save):
    watch.render_watchlist_save(account, st.session_state["test_draft"])
'''


class WatchlistConfirmationTest(TestCase):
    def test_unknown_confirm_is_tied_to_exact_draft_and_counts_deduplicate(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_string(_WATCHLIST_UI).run()
        app.session_state["test_draft"] = ["2330.TW", "ABCD", "ABCD"] + [""] * 9
        app.run()
        self.assertTrue(app.button(key="trader_watchlist_save").disabled)
        self.assertTrue(any("ABCD" in item.value for item in app.warning))
        self.assertTrue(any("草稿可掃描 2 檔" in item.value and "雲端已儲存 1 檔" in item.value for item in app.caption))
        app.checkbox[0].check().run()
        self.assertFalse(app.button(key="trader_watchlist_save").disabled)

        app.session_state["test_draft"] = ["2330.TW", "9999.TW"] + [""] * 10
        app.run()
        self.assertTrue(app.button(key="trader_watchlist_save").disabled)
        self.assertEqual(app.session_state["test_saves"], [])
        self.assertTrue(any("9999.TW" in item.value for item in app.warning))
        app.checkbox[0].check().run()
        app.button(key="trader_watchlist_save").click().run()
        self.assertEqual(len(app.session_state["test_saves"]), 1)

    def test_full_clear_needs_own_confirmation_and_updates_saved_count(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_string(_WATCHLIST_UI).run()
        app.session_state["test_draft"] = [""] * 12
        app.run()
        self.assertTrue(app.button(key="trader_watchlist_save").disabled)
        self.assertIn("確認清空", app.checkbox[0].label)
        self.assertEqual(app.session_state["test_saves"], [])
        app.checkbox[0].check().run()
        app.run()
        self.assertEqual(app.session_state["test_saves"], [])
        app.checkbox[0].uncheck().run()
        self.assertTrue(app.button(key="trader_watchlist_save").disabled)
        self.assertEqual(app.session_state["test_saves"], [])
        app.checkbox[0].check().run()
        app.button(key="trader_watchlist_save").click().run()
        self.assertEqual(app.session_state["test_saves"], [(("",) * 12, 3)])
        self.assertFalse(app.checkbox)
        self.assertFalse(any("儲存後會清空" in item.value for item in app.warning))
        self.assertTrue(any("自選股已儲存到帳號" in item.value for item in app.success))
        app.run()
        self.assertEqual(app.session_state["test_saves"], [(("",) * 12, 3)])
        self.assertFalse(app.success)
        self.assertTrue(any("雲端已儲存 0 檔" in item.value for item in app.caption))

    def test_aliases_save_once_as_canonical_slots_and_unknowns_remain_for_review(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_string(_WATCHLIST_UI).run()
        app.session_state["test_draft"] = ["2603", "2603.TW", "3293", "9999"] + [""] * 8
        app.run()
        self.assertTrue(any("2603 → 2603.TW" in item.value for item in app.caption))
        self.assertTrue(any("草稿可掃描 3 檔" in item.value for item in app.caption))
        self.assertTrue(any("9999" in item.value for item in app.warning))
        self.assertTrue(app.button(key="trader_watchlist_save").disabled)
        app.checkbox[0].check().run()
        app.button(key="trader_watchlist_save").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["test_saves"],
                         [(("2603.TW", "", "3293.TWO", "9999") + ("",) * 8, 3)])
