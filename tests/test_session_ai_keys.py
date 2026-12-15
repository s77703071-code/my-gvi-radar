from unittest import TestCase
from zhengxu.panel import _clear_user_ai_keys


class UserAIKeysTest(TestCase):
    def test_clear_only_removes_session_key_inputs(self):
        state = {
            "gemini_api_key_input": "fake-a", "openai_api_key_input": "fake-b",
            "openai_model_input": "model", "unrelated_report": "report",
        }
        _clear_user_ai_keys(state)
        _clear_user_ai_keys(state)
        self.assertEqual(state, {"openai_model_input": "model", "unrelated_report": "report"})
