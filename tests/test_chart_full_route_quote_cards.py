from contextlib import ExitStack
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from zhengxu import application, panel, stock_diagnosis, workbench
from zhengxu.quote_contract import MarketQuote, QuoteKind, QuoteStatus


ACCOUNT = {"id": 17, "supabase_user_id": "00000000-0000-0000-0000-000000000017"}
SCRIPT = "from zhengxu.application import run\nrun()"


@pytest.mark.parametrize("query,symbol", [("長榮", "2603.TW"), ("富喬", "1815.TWO"), ("2886", "2886.TW")])
def test_search_into_chart_renders_both_quote_cards_and_both_chart_modes(query, symbol, caplog):
    """Exercise the real entry and both tabs in the same Streamlit run."""
    day = date(2026, 12, 16)
    quote = MarketQuote(symbol, "測試日線來源", QuoteKind.CHART_BAR, QuoteStatus.AVAILABLE,
                        Decimal("280"), day, "TWD")
    frame = pd.DataFrame({"Open":279, "High":282, "Low":278, "Close":280, "Volume":150},
                         index=pd.bdate_range(end=day, periods=60))
    db = Mock()
    db.connect.return_value.cursor.return_value.fetchone.return_value = None
    with ExitStack() as stack:
        for module, patches in [
            (application, {"init_db": Mock(), "render_account_gate": Mock(return_value=ACCOUNT),
                           "read_access": Mock(return_value={}), "_render_investment_workbench":
                           lambda *_: workbench._render_workbench_header()}),
            (workbench, {"_render_market_overview": Mock()}),
            (panel, {"_render_market_overview": Mock()}),
            (stock_diagnosis, {"sqlite3": db, "render_official_close": Mock(),
                "_diagnosis_valuation_inputs": Mock(return_value=(None, None, None, None, "", "", "", None)),
                "signature_save_to_db": Mock(), "load_chart_market_quote": Mock(return_value=(frame, quote)),
                "calculate_chip_and_backtest": Mock(return_value=(frame, "測試籌碼", None))}),
        ]:
            for name, value in patches.items():
                stack.enter_context(patch.object(module, name, value))
        stack.enter_context(patch.object(stock_diagnosis.yf, "Ticker", return_value=SimpleNamespace(info={})))
        app = AppTest.from_string(SCRIPT).run()
        app.text_input(key="workbench_search_input").set_value(query)
        next(w for w in app.button if w.label == "搜尋").click().run()
        for mode in (False, True):
            if mode:
                app.checkbox(key="show_legacy_chart").check().run()
            assert not app.exception
            errors = [w.value for w in app.error]
            assert not errors, (errors, caplog.text)
            assert app.session_state["selected_stock_input"] == symbol
            assert sum(x.label == "最新 K 棒價格" and "280.00" in x.value for x in app.metric) == 2
            assert sum("測試日線來源" in x.value and "2026-12-16" in x.value for x in app.caption) == 2
            assert len(app.get("plotly_chart" if mode else "iframe")) >= 1
