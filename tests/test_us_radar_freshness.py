from contextlib import ExitStack
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from zhengxu import application, panel, radar_view
from zhengxu.module_registry import RADAR_DISPLAY_NAME


def test_real_us_radar_reports_yahoo_bar_dates_and_new_york_close_on_refresh():
    # 2026-12-16 18:39 Taipei, before the next NY open.
    class ScanClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 16, 10, 39, tzinfo=timezone.utc).astimezone(tz)

    dates = {"AAPL": "2026-12-14", "NVDA": "2026-12-15", "MSFT": None}
    def bars(symbol, **_kwargs):
        day = dates[symbol]
        if day is None:
            return pd.DataFrame(columns=["Close", "Volume"])
        return pd.DataFrame({"Close": [100.] * 60, "Volume": [50] * 60},
                            index=pd.bdate_range(end=day, periods=60))
    with ExitStack() as stack:
        def override(module, **attrs):
            for key, value in attrs.items():
                stack.enter_context(patch.object(module, key, value))
        override(application, init_db=lambda: None, render_account_gate=lambda: {"id": 17},
                 read_access=lambda *_: {}, _render_investment_workbench=lambda *_: None)
        override(panel, _render_market_overview=lambda *_: None)
        override(radar_view, AUTO_US_UNIVERSE=tuple(dates), DB_FILE=":memory:", datetime=ScanClock,
                 signature_save_to_db=lambda *a, **k: {},
                 calculate_chip_and_backtest=lambda *_: (None, "資料不足", None))
        override(radar_view.yf, Ticker=lambda _: SimpleNamespace(info={"bookValue": 10, "returnOnEquity": .1}),
                 download=bars)
        app = AppTest.from_string("from zhengxu.application import run\nrun()").run()
        next(w for w in app.button if w.label == RADAR_DISPLAY_NAME and w.key.startswith("workbench_menu_")).click().run()
        next(w for w in app.button if "掃描美股核心名單" in w.label).click().run()

        for _ in range(2):
            assert not app.exception
            assert any("Yahoo Finance" in c.value and "2026-12-15" in c.value for c in app.caption)
            assert any("2 檔日期未與最近已收盤交易日一致" in w.value for w in app.warning)
            rows = next(w.value for w in app.dataframe if list(w.value.columns) == ["股票代碼", "行情日期", "狀態"])
            assert dict(zip(rows["股票代碼"], rows["行情日期"])) == {"AAPL": "2026-12-14", "MSFT": "待核對"}
            app.run()
