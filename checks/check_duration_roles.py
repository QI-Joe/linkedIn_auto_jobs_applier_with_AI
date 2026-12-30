"""岗位年限回归，使用脱敏履历，不联网。"""
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from src.panel.linkedin_answers import LinkedInAnswers
from src.panel.profile_answers import jobsdb_answers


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

    def assert_both(self, question: str, answer: str, months: int, scope: str = "close",
                    options: list[str] | None = None) -> None:
        choices = self.options if options is None else options
        kind = "select" if choices else "text"
        code = chr(65 + choices.index(answer)) if choices else answer
        reply = json.dumps(dict(scope=scope, answer=code, months=months))
        form = [{"question": question, "type": kind, "options": choices}]
        ask = Mock(return_value=reply)
        with patch("src.panel.profile_answers.load_profile", return_value=self.profile):
            self.assertEqual(jobsdb_answers(form), {})
            self.assertEqual(jobsdb_answers(form, ask=ask), {question: answer})
        bot = LinkedInAnswers("Engineer", "harness", Mock(), Path("unused"))
        bot.profile = self.profile
        bot.ask = Mock(return_value=reply)
        self.assertEqual(bot(question, choices, kind), answer)
        self.assertEqual(bot.ask.call_count, 2)
        self.assertEqual(ask.call_count, 2)
        for payload in (ask.call_args.args[1], bot.ask.call_args.args[0]):
            self.assertEqual(list(payload["options"].values()), choices)
            self.assertEqual(payload["candidate_years"]["ai engineering"], 2)
            self.assertEqual(payload["question"], question)

    def test_job_aliases_do_not_cap_the_answer(self) -> None:
        for title in ("Software Development Engineer", "SDE", "AI Engineer", "AI Engineering"):
            self.assert_both(f"How many years' experience do you have as an {title}?", "3 years", 36)

    def test_text_years(self) -> None:
        self.assert_both("How many years of Artificial Intelligence (AI) experience do you have?",
                         "4", 48, options=[])

    def test_threshold(self) -> None:
        self.assert_both("Do you have at least 2 years of experience as an AI Engineer?",
                         "Yes", 24, "specific", ["No", "Yes"])
        self.assert_both("Do you have 3+ years of AI engineering experience?",
                         "No", 24, "specific", ["No", "Yes"])

    def test_full_time_scope(self) -> None:
        self.assert_both("How many years of full-time work experience do you have with AI Engineering?",
                         "1 year", 12, "specific")

    def test_industry_scope(self) -> None:
        self.assert_both("How many years of work experience do you have with AI engineering in finance?",
                         "No experience", 0, "specific")
