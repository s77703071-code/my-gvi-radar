from unittest import TestCase
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from zhengxu import member_store_view
from zhengxu.foundation import ServiceReadError


PAGE = """
from zhengxu.member_store_view import render_member_store
render_member_store({"id": 7})
"""
ADMIN = "gvi_can_publish_competition"
MEMBER = "gvi_member_store"
ADMIN_VIEW = "gvi_member_store_admin"
CATALOG = {"catalog": [], "recent_redemptions": []}


class MemberStoreAdminProbe(TestCase):
    def test_optional_failed_or_unconfirmed_admin_keeps_member_catalog(self):
        for response in (ServiceReadError(403), ServiceReadError(), RuntimeError(), False, 1):
            with self.subTest(response=response):
                def rpc(_, procedure, __):
                    if procedure == ADMIN:
                        if isinstance(response, Exception):
                            raise response
                        return response
                    self.assertEqual(procedure, MEMBER)
                    return CATALOG

                with patch.object(member_store_view, "feature_enabled", return_value=True), patch.object(
                    member_store_view, "request_simulation_rpc", side_effect=rpc
                ) as backend:
                    app = AppTest.from_string(PAGE).run()
                    self.assertFalse(app.exception or app.warning)
                    self.assertTrue(any(item.value == "目前沒有可兌換品項。" for item in app.info))
                    self.assertFalse(any(item.label == "商城工作區" for item in app.radio))
                    self.assertEqual([call.args[1] for call in backend.call_args_list], [ADMIN, MEMBER])

    def test_member_read_denial_remains_an_error(self):
        def rpc(_, procedure, __):
            if procedure == ADMIN:
                raise ServiceReadError(403)
            self.assertEqual(procedure, MEMBER)
            raise ServiceReadError(403)

        with patch.object(member_store_view, "feature_enabled", return_value=True), patch.object(
            member_store_view, "request_simulation_rpc", side_effect=rpc
        ) as backend:
            app = AppTest.from_string(PAGE).run()
        self.assertFalse(app.exception)
        self.assertTrue(any(item.value == "目前帳號無法讀取這項資料。" for item in app.warning))
        self.assertFalse(any(item.value == "目前沒有可兌換品項。" for item in app.info))
        self.assertFalse(any(item.label == "商城工作區" for item in app.radio))
        self.assertEqual([call.args[1] for call in backend.call_args_list], [ADMIN, MEMBER])

    def test_verified_admin_workflow_still_opens_management(self):
        replies = {ADMIN: True, MEMBER: CATALOG, ADMIN_VIEW: []}
        with patch.object(member_store_view, "feature_enabled", return_value=True), patch.object(
            member_store_view, "request_simulation_rpc", side_effect=lambda _, p, __: replies[p]
        ) as backend:
            app = AppTest.from_string(PAGE).run()
            next(item for item in app.radio if item.label == "商城工作區").set_value("管理商城").run()
        self.assertFalse(app.exception)
        self.assertTrue(any(item.value == "尚無已發布品項。" for item in app.info))
        self.assertEqual([call.args[1] for call in backend.call_args_list], [ADMIN, MEMBER, ADMIN, ADMIN_VIEW])
