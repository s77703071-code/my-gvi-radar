from copy import deepcopy
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from zhengxu import research_drafts as drafts

A = "00000000-0000-0000-0000-000000000011"
B = "00000000-0000-0000-0000-000000000022"


def app():
    import streamlit as st
    from zhengxu.research_workflow_view import render_research_workflow

    account = st.session_state["test_account"]
    render_research_workflow(account, None, demo_only=st.session_state.get("test_demo", False))


def ui(account=A):
    screen = AppTest.from_function(app)
    screen.session_state["test_account"] = {"id": 1, "supabase_user_id": account}
    return screen.run()


def button(view, label):
    return next(item for item in view.button if item.label == label)


def test_draft_tab_defaults_off_and_stays_out_of_fixed_demo(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("Draft service must not be called.")

    monkeypatch.delenv(drafts.FEATURE, raising=False)
    monkeypatch.setattr(drafts, "research_table_request", unexpected)
    view = ui()
    assert not view.exception
    assert all("私人草稿" not in radio.options for radio in view.radio)
    monkeypatch.setenv(drafts.FEATURE, "1")
    view.session_state["test_demo"] = True
    view.run()
    assert not view.exception
    assert all("私人草稿" not in radio.options for radio in view.radio)


def test_draft_renderer_create_edit_switch_account_and_delete(monkeypatch):
    monkeypatch.setenv(drafts.FEATURE, "1")
    storage, writes = {}, []

    def request(account, table, method, *, params, payload, representation):
        assert table == drafts.TABLE
        owner = account["supabase_user_id"]
        if method == "GET":
            assert params["user_id"] == f"eq.{owner}" and not representation
            rows = list(storage.get(owner, {}).values())
        else:
            writes.append(method)
            assert representation
            if method == "POST":
                assert payload["user_id"] == owner and "user_id" not in params
                item = {**payload, "revision": 1}
                storage.setdefault(owner, {})[item["draft_id"]] = item
                rows = [item]
            else:
                assert params["user_id"] == f"eq.{owner}"
                identifier = params["draft_id"].removeprefix("eq.")
                record = storage[owner][identifier]
                assert params["revision"] == f"eq.{record['revision']}"
                if method == "PATCH":
                    assert "revision" not in payload
                    record.update(payload)
                    record["revision"] += 1
                else:
                    assert method == "DELETE" and payload is None
                    del storage[owner][identifier]
                rows = [record]
        status = 201 if method == "POST" else 200
        return SimpleNamespace(status_code=status, json=lambda: deepcopy(rows))

    monkeypatch.setattr(drafts, "research_table_request", request)
    view = ui()
    view.radio(key="workbench_research_area").set_value("私人草稿").run()
    assert not view.exception and not writes
    view.text_input[0].set_value("長榮研究")
    view.text_input[1].set_value("2603.tw")
    view.text_area[0].set_value("研究" * 1001)
    button(view, "新增草稿").click().run()
    assert not view.exception and not writes and view.warning
    view.text_area[0].set_value("待確認獲利資料")
    button(view, "新增草稿").click().run()
    assert not view.exception and writes == ["POST"] and view.success
    draft_id = next(iter(storage[A]))
    assert storage[A][draft_id]["symbol"] == "2603.TW"
    assert view.text_input[0].value == ""

    view.selectbox[0].set_value(draft_id).run()
    assert not view.exception and view.text_area[0].value == "待確認獲利資料"
    view.text_area[0].set_value("更新後備註")
    button(view, "更新草稿").click().run()
    assert not view.exception
    assert storage[A][draft_id]["note"] == "更新後備註"

    view.session_state["test_account"] = {"id": 1, "supabase_user_id": B}
    view.run()
    assert not view.exception and view.selectbox[0].options == ["建立新草稿"]
    assert view.text_area[0].value == ""
    view.session_state["test_account"] = {"id": 1, "supabase_user_id": A}
    view.run()
    view.selectbox[0].set_value(draft_id).run()
    button(view, "刪除草稿").click().run()
    assert not view.exception and draft_id in storage[A] and view.warning
    view.checkbox[0].check()
    button(view, "刪除草稿").click().run()
    assert not view.exception and draft_id not in storage[A] and writes == ["POST", "PATCH", "DELETE"]


def test_foreign_draft_response_disables_editor(monkeypatch):
    monkeypatch.setenv(drafts.FEATURE, "1")
    monkeypatch.setattr(drafts, "research_table_request", lambda *args, **kwargs: SimpleNamespace(
        status_code=200, json=lambda: [{"user_id": B}]
    ))
    view = ui()
    view.radio(key="workbench_research_area").set_value("私人草稿").run()
    assert not view.exception and view.warning and not view.text_area
