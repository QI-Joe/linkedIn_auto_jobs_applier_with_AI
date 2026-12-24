"""岗位年限回归，使用脱敏履历，不联网。"""
from datetime import date
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

from src.panel.answers import months_by_topic, supported_answer
from src.panel.experience import experience_request
from src.panel.linkedin_answers import LinkedInAnswers
from src.panel.profile_answers import answers_from_profile


class DurationRoleTests(TestCase):
    def setUp(self) -> None:
        self.profile = {
            "experience_details": [
                {"position": "Research Assistant", "employment_period": "01/2021 - 01/2024",
                 "skills_acquired": ["Machine Learning"]},
                {"position": "Full Stack Software Engineer Intern", "employment_period": "12/2023 - 03/2024"},
                {"position": "AI Engineering", "employment_period": "01/2024 - 05/2025",
                 "employment_type": "full-time", "skills_acquired": ["Backend engineering"]}],
            "application_preferences": {"skill_years": {"ai engineering": 2}},
        }
        self.options = ["No experience", "1 year", "2 years", "3 years", "4 years"]

    def assert_both(self, question: str, expected: str, kind: str = "select",
                    options: list[str] | None = None) -> None:
        choices = self.options if options is None else options
        form = [{"question": question, "type": kind, "options": choices}]
        self.assertEqual(answers_from_profile(form, self.profile), {question: expected})
        bot = LinkedInAnswers("Engineer", "mock", Mock(), Path("unused"))
        bot.profile = self.profile
        bot.preferences = self.profile["application_preferences"]
        bot.client = Mock()
        self.assertEqual(bot(question, choices, kind), expected)
        bot.client.invoke.assert_not_called()

    def test_jobsdb_software_development_engineer(self) -> None:
        # 实习与后端工程按日期去重，不能累加重叠月份。
        question = "How many years' experience do you have as a Software Development Engineer?"
        self.assert_both(question, "1 year")
        self.assert_both(question, "1", "text", [])
        self.assert_both("How many years’ experience do you have as an SDE?", "1 year")
        months = months_by_topic(self.profile["experience_details"], date(2026, 1, 1))
        self.assertEqual(months["software engineering"], 17)
        self.assertEqual(months["software development engineer"], 17)

    def test_confirmed_ai_engineering_and_broad_ai(self) -> None:
        for topic in ["AI Engineering", "AI Engineer", "Artificial Intelligence (AI) Engineering",
                      "Artificial Intelligence Engineer"]:
            with self.subTest(topic=topic):
                self.assert_both(f"How many years of {topic} experience do you have?", "2 years")
                self.assert_both(f"How many years of work experience do you have with {topic}?", "2", "text", [])
        self.assert_both("How many years of experience do you have as an AI Engineer?",
                         "2-3 years", "select", ["Less than 1 year", "2-3 years", "4+ years"])
        self.assert_both("How many years of work experience do you have with Artificial Intelligence (AI)?",
                         "4 years")

    def test_threshold_and_scope(self) -> None:
        self.assert_both("Do you have at least 2 years of experience as an AI Engineer?", "Yes", "radio", ["No", "Yes"])
        self.assert_both("Do you have 3+ years of AI engineering experience?", "No", "radio", ["No", "Yes"])
        self.assert_both("How many years of full-time experience do you have as an AI Engineer?", "1 year")
        self.assert_both("How many years of professional AI engineering experience do you have?", "1 year")
        self.assert_both("How many years of full time work experience do you have with AI Engineering?", "1 year")
        self.assert_both("How many years of AI Engineering work experience do you have?", "2 years")
        self.profile["experience_details"][-1].pop("employment_type")
        for q in ["How many years of full-time AI engineering experience do you have?",
                  "How many years of experience do you have as a full time AI Engineer?",
                  "How many years of work experience do you have with AI engineering in finance?"]:
            self.assertIsNone(supported_answer(q, self.options, "select", profile=self.profile))

    def test_other_scopes_do_not_become_general(self) -> None:
        request = experience_request("How many years of work experience do you have as a full-time SDE?")
        self.assertIsNotNone(request)
        self.assertEqual(request.scope, "full-time")
        self.assertEqual(request.topic, "software engineering")
        self.assertIsNone(experience_request("How many years have you worked without a visa?"))

    def test_semantic_normalization_cannot_supply_a_duration(self) -> None:
        from src.panel.answers import answer_duration
        from src.panel.experience import Request
        for topic, scope, expected in [
            ("SDE", "work", "1 year"), ("Artificial Intelligence Engineer", "work", "2 years"),
            ("AI Engineer", "full-time", "1 year"), ("AI Engineer", "unknown", None),
            ("AI Engineer in finance", "general", None)]:
            request = Request(topic, scope)
            self.assertEqual(answer_duration(request, self.options, "select", profile=self.profile), expected)
        for threshold in (True, -1, "3"):
            request = Request("AI Engineer", "work", threshold)
            self.assertIsNone(answer_duration(request, ["Yes", "No"], "radio", profile=self.profile))

    def test_programmer_requires_design_and_implementation_in_same_job(self) -> None:
        self.profile["application_preferences"]["infer_related_skills"] = True
        job = self.profile["experience_details"][-1]
        job["key_responsibilities"] = ["Restructured an application backend. Deployed the application."]
        question = "How many years' experience do you have as an analyst programmer?"
        self.assertIsNone(supported_answer(question, self.options, "select", profile=self.profile))
        job["key_responsibilities"].append("Improved the architecture for asynchronous requests.")
        self.assert_both(question, "1 year")
        specific = question.replace("an analyst", "a Java analyst")
        self.assertIsNone(supported_answer(specific, self.options, "select", profile=self.profile))
