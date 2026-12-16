import pytest
from streamlit.testing.v1 import AppTest
from zhengxu.account_research_notes import validated_note


def test_targets_require_positive_and_ordered_values():
    for values in ((0, None, None), (None, 3, None), (None, 5, 4), (float("nan"), None, None)):
        with pytest.raises(ValueError):
            validated_note("example", *values)
    assert validated_note(" reason ", 100, 80, 115)["note"] == "reason"


def test_notes_survive_new_signed_in_session():
    from unittest.mock import patch
    import zhengxu.account_research_notes as notes

    saved = {}
    def rpc(account, route, values):
        key = (account["id"], values.get("p_kind"), values.get("p_item"))
        if route == "gvi_read_account_research_note":
            return saved.get(key)
        saved[key] = {field: values["p_" + field] for field in notes.EMPTY_NOTE}
        return {"saved":True}

    script = """
from zhengxu.account_research_notes import render_research_notes
render_research_notes({"id": 1, "supabase_user_id":"00000000-0000-0000-0000-000000000001"}, "watch", {"2603.TW":"長榮"})
"""
    with patch.object(notes,"request_simulation_rpc",rpc), patch.object(notes,"feature_enabled",return_value=True):
        first = AppTest.from_string(script).run()
        first.checkbox[0].check().run()
        assert not first.exception
        first.text_area[0].set_value("觀察現金流")
        first.button[1].click().run()
        assert saved[(1,"watch","2603.TW")]["note"] == "觀察現金流"
        second = AppTest.from_string(script).run()
        second.checkbox[0].check().run()
        assert second.text_area[0].value == "觀察現金流"
        assert "2,000 字" in second.text_area[0].label
        over_limit = "觀" * 2000 + "尾"
        second.text_area[0].set_value(over_limit)
        second.button[1].click().run()
        assert not second.exception
        assert second.text_area[0].value == over_limit
        assert "未變更已保存" in second.error[0].value
        assert saved[(1,"watch","2603.TW")]["note"] == "觀察現金流"

        exact_limit = "研" * 1999 + "尾"
        second.text_area[0].set_value(exact_limit)
        second.button[1].click().run()
        assert not second.exception
        assert saved[(1,"watch","2603.TW")]["note"] == exact_limit
