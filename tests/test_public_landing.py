from unittest import TestCase
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from zhengxu.account_view import _public_information_url


class PublicLandingTest(TestCase):
    def test_demo_opens_without_account(self):
        app = AppTest.from_string(
            "from zhengxu.account_view import render_account_gate\nrender_account_gate()"
        ).run()
        self.assertFalse(app.exception)
        self.assertTrue(app.button(key="open_account_login"))
        app.button(key="open_public_demo").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.button(key="close_public_demo"))
        self.assertTrue(any("研究工作流" in item.value for item in app.subheader))
        app.button(key="close_public_demo").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.button(key="open_account_login"))

    def test_only_https_configured_links_appear(self):
        with patch.dict("os.environ", {"GVI_PUBLIC_TERMS_URL": "https://example.org/terms"}):
            self.assertEqual(_public_information_url("GVI_PUBLIC_TERMS_URL"), "https://example.org/terms")
        for invalid in ("http://example.org", "https://user:password@example.org", "https://"):
            with patch.dict("os.environ", {"GVI_PUBLIC_TERMS_URL": invalid}):
                self.assertEqual(_public_information_url("GVI_PUBLIC_TERMS_URL"), "")
