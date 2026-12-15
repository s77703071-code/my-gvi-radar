from unittest import TestCase
from unittest.mock import patch

from zhengxu import portfolio


class StagingPortfolioContract(TestCase):
    user = {"id": 4, "supabase_user_id": "0cc6951e-ee5b-47d0-a797-d82553fe809c", "access_token": "test-only"}

    def test_staging_reads_require_known_route_owner_and_project(self):
        with patch.dict("os.environ", {"GVI_PORTFOLIO_PILOT_UID": self.user["supabase_user_id"]}), patch.object(
            portfolio, "_supabase_auth_config", return_value=(portfolio.STAGING_PORTFOLIO_URL, "fixture")
        ), patch.object(portfolio, "_dual_grid_public_api_key", return_value=True) as key, patch.object(
            portfolio.requests, "request"
        ) as send:
            for route in portfolio.STAGING_PORTFOLIO_READS:
                portfolio._portfolio_pilot_request(self.user, route)
                self.assertEqual(send.call_args.args[0], "GET")
                self.assertEqual(send.call_args.kwargs["headers"]["Accept-Profile"], "gvi_portfolio_pilot_api")
                self.assertFalse(send.call_args.kwargs["allow_redirects"])
                key.assert_called_with("fixture", portfolio.STAGING_SUPABASE_PROJECT_REF)
            send.reset_mock()
            for route, payload in (("read_imported_portfolio", {}), ("write_position", {}), ("unlisted_read", None)):
                with self.subTest(route=route, payload=payload), self.assertRaises(ValueError):
                    portfolio._portfolio_pilot_request(self.user, route, payload)
            with self.assertRaises(portfolio.ServiceReadError):
                portfolio._portfolio_pilot_request({**self.user, "supabase_user_id": None}, "read_imported_portfolio")
            key.return_value = False
            with self.assertRaises(ValueError):
                portfolio._portfolio_pilot_request(self.user, "read_imported_portfolio")
            send.assert_not_called()
