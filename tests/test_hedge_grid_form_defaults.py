"""Check that basic hedge research can submit without irrelevant fields."""

import unittest

from streamlit.testing.v1 import AppTest


def run_app(mode="fixed"):
    import streamlit as st
    from zhengxu.foundation import AccountScope
    from zhengxu.hedge_grid_view import _hedge_form

    submitted, symbol, hedge, _, _, plan, _, (_, costs), _, _, _, _ = _hedge_form(
        "2603.TW", mode, False, AccountScope(1,None))
    if submitted:
        st.write(f"{symbol}/{hedge} {plan.total}/{plan.reserve} {costs}")


class HedgeFormDefaultsTest(unittest.TestCase):
    def test_fixed_does_not_require_or_expose_four_level_inputs(self):
        app = AppTest.from_function(run_app).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox[0].value, "00632R.TW")
        labels = [item.label for item in app.number_input]
        self.assertIn("固定使用預留資金（%）", labels)
        self.assertFalse(any("級回撤起點" in label or "級預留使用率" in label for label in labels))
        self.assertTrue(all(field.value is not None for field in app.number_input))
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("2603.TW/00632R.TW 100000.0/20000.0" in item.value for item in app.markdown))


if __name__ == "__main__":
    unittest.main()
