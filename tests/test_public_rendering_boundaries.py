from unittest import TestCase

from zhengxu.research_ai import report_text_to_email_html


class ReportRenderingTest(TestCase):
    def test_literal_angle_brackets_and_markup_in_link_target_do_not_become_html(self):
        result = report_text_to_email_html(
            '<sample> **數字 & 文字** [來源](https://example.org/reports?label=**QARP**&start=1)'
        )
        self.assertIn("&lt;sample&gt;", result)
        self.assertIn("<strong>數字 &amp; 文字</strong>", result)
        self.assertIn('href="https://example.org/reports?label=**QARP**&amp;start=1"', result)
        self.assertNotIn("<sample>", result)

    def test_requires_https_and_a_public_url_shape_for_markup(self):
        result = report_text_to_email_html(
            "[文件](http://example.org/plain) [不接受含身分資料](https://guest@example.org/path)"
        )
        self.assertNotIn("href=", result)
        self.assertIn("文件", result)
