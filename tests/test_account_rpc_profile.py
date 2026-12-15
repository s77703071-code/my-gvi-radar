from types import SimpleNamespace

import pytest

from zhengxu import simulation_api


@pytest.mark.parametrize("rpc,payload,expected_profile", [
    ("gvi_read_account_watchlist", {}, "gvi_portfolio_api"),
    ("gvi_save_account_watchlist",
     {"p_codes": ["2603.TW"] + [""] * 11, "p_revision": 0}, "gvi_portfolio_api"),
    ("gvi_read_account_research_note",
     {"p_kind": "watch", "p_item": "2603.TW"}, "gvi_portfolio_api"),
    ("gvi_save_account_research_note",
     {"p_kind": "watch", "p_item": "2603.TW", "p_note": "測試備註",
      "p_target": None, "p_grid_low": None, "p_grid_high": None}, "gvi_portfolio_api"),
    ("gvi_read_account_watchlist_extra", {}, None),
    ("gvi_read_simulation_ledger", {}, None),
])
def test_profile_is_explicit_and_limited_to_four_post_rpcs(monkeypatch, rpc, payload, expected_profile):
    base = "https://exampleproject.supabase.co"
    key = "sb_publishable_fixture"
    account = {"id": 1, "supabase_user_id": "00000000-0000-0000-0000-000000000001",
               "access_token": "fixture-user-token"}
    monkeypatch.setattr(simulation_api, "_supabase_auth_config", lambda: (base, key))
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(status_code=200, text="null")

    monkeypatch.setattr(simulation_api.requests, "post", post)
    assert simulation_api.request_simulation_rpc(account, rpc, payload) is None
    expected_headers = {"apikey": key, "Authorization": "Bearer fixture-user-token"}
    if expected_profile is not None:
        expected_headers["Content-Profile"] = expected_profile
    assert calls == [(f"{base}/rest/v1/rpc/{rpc}", {
        "json": payload, "timeout": (5, 12), "allow_redirects": False, "headers": expected_headers,
    })]
