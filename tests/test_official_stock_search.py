from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from zhengxu import workbench
from zhengxu.stock_symbol_search import _official_catalog, company_display_name, resolve_stock_symbol


@pytest.mark.parametrize("query,symbol",[
    ("兆豐金","2886.TW"), ("２８８６","2886.TW"), ("合作金庫金融控股股份有限公司","5880.TW"),
    ("和泰車","2207.TW"), ("富喬工業股份有限公司","1815.TWO"), ("富喬","1815.TWO"),
    ("1815","1815.TWO"), ("8069","8069.TWO"), ("臺積電","2330.TW"),
    ("元大臺灣50","0050.TW"), ("００５０","0050.TW"), ("00632r","00632R.TW"),
    ("AAPL","AAPL"), ("0700.hk","0700.HK"),
])
def test_stock_search_supports_exact_issuer_names_and_verified_short_codes(query,symbol):
    assert workbench._stock_search_lookup(query) == (symbol,None)


def test_does_not_guess_market_or_change_explicit_user_input_silently():
    for query in ("9999","1815.TW","長榮海"):
        code, why = workbench._stock_search_lookup(query)
        assert code is None and "目前標的未更改" in why
    assert "1815.TWO" in workbench._stock_search_lookup("1815.TW")[1]
    assert resolve_stock_symbol("富喬",{"9999.TW":"富喬"})[0] is None
    assert company_display_name("0050.TW") == "元大台灣50"
    assert len(_official_catalog()[0])==2286


def test_workbench_search_then_sidebar_use_the_same_canonical_symbol():
    script = """
import streamlit as st
from zhengxu.workbench import _render_sidebar_stock_search, _render_workbench_header
from zhengxu.stock_symbol_search import company_display_name
symbol = _render_sidebar_stock_search()
if "sidebar_strategy_selector" not in st.session_state:
    _render_workbench_header()
else:
    st.subheader(f"{company_display_name(symbol)}（{symbol}）")
"""
    with patch.object(workbench, "_render_market_overview"):
        app=AppTest.from_string(script).run()
        app.text_input(key="workbench_search_input").set_value("兆豐金")
        next(w for w in app.button if w.label=="搜尋").click().run()
        assert not app.exception and app.subheader[0].value == "兆豐金（2886.TW）"
        app.text_input(key="stock_search_query").set_value("1815")
        next(w for w in app.button if w.label=="開啟個股 K 線").click().run()
        assert not app.exception and app.subheader[0].value == "富喬（1815.TWO）"
