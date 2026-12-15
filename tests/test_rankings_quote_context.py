from datetime import date
from unittest import TestCase
from unittest.mock import Mock, patch

import pandas as pd

from zhengxu import rankings_quote_context as module


class InstitutionalQuoteContextTest(TestCase):
    def test_iso_gregorian_and_roc_are_the_same_date(self):
        for raw in ("2026-12-15", "20261215", "1151215", "115/12/15"):
            self.assertEqual(module.ranking_session_date(raw), date(2026, 12, 15))

    def test_never_substitutes_day_or_duplicate(self):
        frame = pd.DataFrame({"Close":[25.5],"Volume":[1200]},
                             index=pd.DatetimeIndex(["2026-12-15"], tz="Asia/Taipei"))
        self.assertEqual(module._same_session_quote(frame, date(2026, 12, 15)), (25.5, 1200))
        self.assertIsNone(module._same_session_quote(frame, date(2026, 12, 16)))
        self.assertIsNone(module._same_session_quote(pd.concat([frame,frame]), date(2026, 12, 15)))

    def test_flags_large_ratio_and_passes_exact_day_to_reader(self):
        with patch.object(module,"st",Mock()) as st, patch.object(module,"_public_quote",return_value=None) as quotes:
            module.render_ranking_quote_context("1234.TW", {"資料日期":"1151215","佔股本比(%)":1.3293})
        quotes.assert_called_once_with("1234.TW",date(2026,12,15))
        self.assertIn("請查證", st.warning.call_args.args[0])
        self.assertIn("不以其他日期替代", st.caption.call_args.args[0])
