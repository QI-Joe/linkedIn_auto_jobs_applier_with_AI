"""只使用合成履历、假网站反馈和本机模型桩。"""
import json
from unittest import TestCase
from unittest.mock import Mock

from src.panel.answer_fallback import supplement
from src.panel.semantic_answers import semantic_answer


class SemanticLoopTests(TestCase):
    def setUp(self) -> None:
        self.profile = {"experience_details": [
            {"position": "Developer", "skills_acquired": ["Python"]},
            {"position": "Engineer", "skills_acquired": ["SQL"]}]}

    def test_invalid_response_and_wrong_reference_can_recover(self) -> None:
        ask = Mock(side_effect=[
            "not json", '{"answer":"A","evidence":[8]}', '{"answer":"A","evidence":[1]}'])
        answer = semantic_answer(self.profile, "Have you worked with SQL?", ["Yes", "No"], "radio", ask)
        self.assertEqual(answer, "Yes")
        first, second, last = [call.args[0] for call in ask.call_args_list]
        self.assertNotIn("correction", first)
        self.assertNotIn("tool_fact_ids", last)
        self.assertIn("JSON", second["correction"])
        self.assertTrue(last["final_attempt"])
        self.assertIn("fact IDs", last["correction"])
        self.assertNotIn("not json", json.dumps(last))

    def test_repeat_reaches_final_attempt(self) -> None:
        ask = Mock(return_value='{"answer":null,"evidence":[]}')
        self.assertIsNone(semantic_answer(self.profile, "Describe your research.", [], "text", ask, required=True))
        self.assertEqual(ask.call_count, 3)

    def test_website_feedback_shortens_locally_without_sending_the_previous_value(self) -> None:
        rejected = "Secret rejected wording"
        ask = Mock(side_effect=[json.dumps({"answer": rejected, "evidence": [0]}),
                                '{"answer":"I used Python.","evidence":[0]}'])
        answer = supplement(self.profile, "Describe your skills.", [], "textarea", ask, rejected_answer=rejected)
        self.assertEqual(answer, "I used Python.")
        self.assertEqual(ask.call_count, 2)
        for call in ask.call_args_list:
            self.assertNotIn(rejected, str(call))
            self.assertLess(call.args[1]["max_length"], len(rejected))
            self.assertIn("form rejected", call.args[1]["correction"])

    def test_no_experimentation_on_sensitive_or_numeric_fields_or_options(self) -> None:
        ask = Mock()
        for question in ("How many years of experience?", "Describe sanctions", "Digits only", "Current pay?"):
            self.assertIsNone(supplement(self.profile, question, [], "text", ask, rejected_answer="test"))
        self.assertIsNone(semantic_answer(self.profile, "Have you used SQL?", ["No", "Yes"], "radio",
                                          ask, rejected_answer="No"))
        ask.assert_not_called()
