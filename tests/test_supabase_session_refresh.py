from unittest import TestCase
from unittest.mock import Mock

from requests.exceptions import Timeout
from zhengxu.accounts import _refresh_account_session


class AuthRefresh(TestCase):
    own_id = "eb4f5e56-05f1-42c8-a127-e1413e3c9641"
    account = {"id": 1, "supabase_user_id": own_id, "refresh_token": "old",
               "access_token": "old access", "access_expires_at": 1020}

    def response(self, **extra):
        return {"user": {"id": self.own_id}, "access_token": "new access",
                "refresh_token": "new", "expires_in": 3600, **extra}

    def test_refresh_rotates_only_near_expiry(self):
        request = Mock(return_value=self.response())
        self.assertIs(_refresh_account_session(self.account, request=request, clock=lambda: 100), self.account)
        request.assert_not_called()
        refreshed = _refresh_account_session(self.account, request=request, clock=lambda: 1000)
        self.assertEqual((refreshed["access_token"], refreshed["refresh_token"], refreshed["access_expires_at"]),
                         ("new access", "new", 4600))
        self.assertEqual(refreshed["id"], self.account["id"])
        request.assert_called_once_with("token?grant_type=refresh_token", {"refresh_token": "old"})
        self.assertEqual(self.account["refresh_token"], "old")

    def test_rejected_or_mismatched_never_signs_in(self):
        self.assertIsNone(_refresh_account_session(self.account,
                          request=Mock(side_effect=ValueError()), clock=lambda: 1000))
        self.assertIsNone(_refresh_account_session(self.account,
                          request=Mock(return_value=self.response(user={"id": "wrong"})), clock=lambda: 1000))
        self.assertIsNone(_refresh_account_session(self.account,
                          request=Mock(return_value=self.response(refresh_token="")), clock=lambda: 1000))

    def test_transient_issue_never_extends_expired_session_and_does_not_loop(self):
        request = Mock(side_effect=Timeout())
        active = _refresh_account_session(self.account, request=request, clock=lambda: 1010)
        self.assertEqual(active["access_expires_at"], 1020)
        self.assertIs(_refresh_account_session(active, request=request, clock=lambda: 1015), active)
        self.assertIsNone(_refresh_account_session(active, request=request, clock=lambda: 1021))
        request.assert_called_once()
