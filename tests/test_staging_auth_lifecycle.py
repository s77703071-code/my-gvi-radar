from unittest import TestCase

from ops import staging_auth_lifecycle as qa


class StagingAuthLifecycle(TestCase):
    subject = "00000000-0000-0000-0000-000000000007"

    def transport(self, *, refresh_failure=False, credential_after_logout=False, different_user=False):
        events = []
        def send(method, path, key, **kwargs):
            events.append((method, path))
            self.assertEqual(key, "sb_publishable_test-fixture")
            token = kwargs.get("token")
            if path.endswith("grant_type=password"):
                self.assertEqual(kwargs["payload"]["password"], "synthetic-only")
                return 200, {"access_token": "access-first", "refresh_token": "refresh-first"}
            if path.endswith("grant_type=refresh_token"):
                if kwargs["payload"]["refresh_token"] == "refresh-first":
                    return ((500, None) if refresh_failure else
                            (200, {"access_token": "access-new", "refresh_token": "refresh-new"}))
                if credential_after_logout:
                    return 200, {"access_token": "unexpected", "refresh_token": "unexpected"}
                return 400, {"error_code": "refresh_token_not_found"}
            if path.endswith("/user"):
                return 200, {"id": self.subject if not different_user else str(qa.UUID(int=8))}
            if path.endswith("gvi_read_account_watchlist"):
                self.assertEqual(token, "access-new")
                self.assertTrue(kwargs["api"])
                self.assertEqual(kwargs["payload"], {})
                return 200, {"revision": 1}
            if path == "/auth/v1/logout?scope=local":
                return 204, None
            self.fail(path)
        return send, events

    def run_probe(self, **options):
        send, events = self.transport(**options)
        return qa.probe("sb_publishable_test-fixture", "a@example.invalid", "synthetic-only",
                        self.subject, send=send), events

    def test_correct_uuid_persists_and_revocation_is_verified(self):
        got, events = self.run_probe()
        self.assertEqual(got, self.subject)
        self.assertEqual(events.count(("GET", "/auth/v1/user")), 2)
        self.assertEqual(events[-2:], [("POST", "/auth/v1/logout?scope=local"),
                                      ("POST", "/auth/v1/token?grant_type=refresh_token")])

    def test_wrong_account_and_bad_or_unrevoked_refresh_fail(self):
        for flags in ({"different_user": True}, {"refresh_failure": True}, {"credential_after_logout": True}):
            with self.subTest(flags=flags), self.assertRaises(qa.ProbeError):
                self.run_probe(**flags)

    def test_no_live_admin_or_production_host_overrides(self):
        def forbidden(*args, **kwargs):
            self.fail("Invalid configuration must not send requests")
        self.assertEqual(qa.BASE, "https://hwvdfzqtsjeduorbvnpw.supabase.co")
        with self.assertRaises(qa.ProbeError):
            qa.probe("sb_secret_invalid", "a@example.invalid", "synthetic-only", self.subject, send=forbidden)
