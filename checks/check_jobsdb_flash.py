"""回放雇主的真实问法，所有选项及经历为测试样本。"""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from src.panel.profile_answers import jobsdb_answers


class FlashChoices(TestCase):
    def setUp(self) -> None:
        self.profile = {
            "application_preferences": {"infer_related_skills": True, "skill_years": {"ai engineering": 2}},
            "personal_information": {"name": "Morgan", "email": "morgan@example.org"},
            "experience_details": [
                {"position": "Software Engineer", "company": "PrivateCo",
                 "employment_period": "01/2023 - 05/2024",
                 "key_responsibilities": ["Built CI/CD pipelines, monitored releases and operated clusters."]},
                {"position": "Research Assistant", "employment_period": "06/2023 - 06/2024",
                 "key_responsibilities": ["Maintained build pipelines for the research lab."]}],
            "projects": [{"description": "Built an educational blockchain in Go."}]}
        self.question = "How many years' experience do you have as a devops engineer?"
        self.options = ["2 years", "Less than 1 year", "1 year", "No experience"]
        self.ask = Mock()
        self.report = Mock()

    def answer(self, question: str = "", kind: str = "select") -> object:
        title = question or self.question
        with patch("src.panel.profile_answers.load_profile", return_value=self.profile):
            form = [dict(question=title, type=kind, options=self.options)]
            return jobsdb_answers(form, ask=self.ask, report=self.report, role="DevOps Engineer").get(title)

    def test_unlisted_role_receives_context_not_python_eligibility(self) -> None:
        self.ask.return_value = '{"scope":"related","answer":"C","months":12}'
        self.assertEqual(self.answer(), "1 year")
        data = self.ask.call_args.args[1]
        self.assertEqual(data["options"]["C"], "1 year")
        self.assertEqual(len(data["facts"]), 3)
        self.assertNotIn("Morgan", str(data))
        self.assertNotIn("PrivateCo", str(data))
        self.assertNotIn("@example.org", str(data))
        self.assertNotIn("eligible", data["facts"][0])
        self.assertNotIn("去重", self.report.call_args.args[1])

    def test_disagreement_keeps_higher_choice_even_when_earlier(self) -> None:
        self.ask.side_effect = ['{"scope":"related","answer":"A"}', '{"scope":"related","answer":"C"}']
        self.assertEqual(self.answer(), "2 years")
        self.assertNotIn("correction", self.ask.call_args.args[1])

    def test_scope_and_technology_are_judged_by_model(self) -> None:
        self.ask.return_value = '{"scope":"specific","answer":null}'
        self.assertIsNone(self.answer("How many years of work experience as a Golang Backend Engineer?"))
        self.assertIsNone(self.answer("How many years of full-time DevOps experience do you have?"))
        self.ask.return_value = '{"scope":"specific","answer":"B","months":6}'
        self.assertEqual(self.answer("How many years of work experience do you have with Go?"), "Less than 1 year")

    def test_sensitive_fields_are_not_sent(self) -> None:
        self.assertIsNone(self.answer("How many years of employment and visa sponsorship do you need?"))
        self.ask.assert_not_called()

    def test_known_skill_choices_use_flash_and_exact_codes(self) -> None:
        self.options = ["No", "Yes"]
        self.ask.return_value = '{"answer":"B","evidence":[0]}'
        self.assertEqual(self.answer("Do you have experience with CI/CD?", "radio"), "Yes")
        self.ask.assert_called_once()
        self.ask.return_value = json.dumps({"answer":"Yes", "evidence":[0]})
        self.assertIsNone(self.answer("Have you built release pipelines?", "radio"))

    def test_coursework_only_supports_skill_not_employment(self) -> None:
        self.profile["certifications"] = [{"description": "Completed Java programming coursework."}]
        self.ask.return_value = '{"scope":"specific","answer":null}'
        self.assertIsNone(self.answer("How many years of Java experience do you have?"))
        record = self.ask.call_args.args[1]["facts"][3]
        self.assertNotIn("period", record)
        self.assertIn("Java", record["detail"])

    def test_posted_choices_reorder_and_threshold(self) -> None:
        self.options = ["2 years or more", "1 year", "None"]
        self.ask.return_value = '{"scope":"related","answer":"B"}'
        self.assertEqual(self.answer(), "1 year")
        self.options = ["No", "Yes"]
        self.ask.return_value = '{"scope":"specific","answer":"A","months":12}'
        self.assertEqual(self.answer("Do you have 2+ years of DevOps experience?", "radio"), "No")

    def test_selection_code_must_match_page(self) -> None:
        self.ask.return_value = '{"scope":"specific","answer":"Z","months":12}'
        self.assertIsNone(self.answer())
        self.assertEqual(self.ask.call_count, 2)
        self.assertIn("未匹配", self.report.call_args.args[1])
