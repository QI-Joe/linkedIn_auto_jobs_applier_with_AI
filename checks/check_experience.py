"""Fictional time spans. No applications or external calls."""
from datetime import date
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from src.panel.experience import build_records, experience_request, select_months, duration_answer
from src.panel.linkedin_answers import LinkedInAnswers


def profile() -> dict:
    return {
        "experience_details": [
            {"position": "Research Assistant", "employment_period": "01/2022 - 07/2023",
             "company": "Private Lab", "skills_acquired": ["Graph Neural Networks"],
             "key_responsibilities": [{"a": "Trained graph neural networks."}, {"b": "Contact me: a@b.com"}]},
            {"position": "AI Engineer Intern", "employment_period": "01/2023 - 02/2024",
             "skills_acquired": ["LLM fine-tuning"]},
            {"position": "Software Engineer", "employment_period": "01/2024 - 04/2025",
             "skills_acquired": ["SQL"], "employment_type": "full-time"}],
        "projects": [{"name": "Demo", "description": "Created a Flask API.", "link": "https://private"},
                     {"name": "Prototype", "description": "Trained an LSTM.", "period": "01/2020 - 01/2021"}],
        "education_details": [{"education_level": "Computer Science", "year_of_completion": 2023}]}


class ExperienceTests(TestCase):
    def setUp(self) -> None:
        self.rows = build_records(profile(), date(2026, 1, 1))
        self.question = "How many years of work experience do you have with Machine Learning?"

    def test_context_and_deduplication(self) -> None:
        text = str([r.summary for r in self.rows])
        for token in ("Private Lab", "a@b.com", "https://", "Computer Science"):
            self.assertNotIn(token, text)
        self.assertIn("Flask API", text)
        req = experience_request(self.question)
        self.assertEqual(select_months(req, self.rows, [0, 1]), 25)
        for bad in ([0, 0], [True], [1, 5], [0, 2], [0, 4], [3], []):
            self.assertIsNone(select_months(req, self.rows, bad), bad)
        general = experience_request("How many years of Machine Learning experience do you have?")
        self.assertEqual(select_months(general, self.rows, [0, 1, 4]), 37)
        self.assertEqual(duration_answer(general, 37, "select", ["1-2 years", "3+ years"]), "3+ years")
        self.assertEqual(duration_answer(req, 35, "number", []), "2")

    def test_special_scopes_and_threshold(self) -> None:
        full = experience_request("How many years of full-time engineering experience do you have?")
        self.assertIsNone(select_months(full, self.rows, [0]))
        self.assertEqual(select_months(full, self.rows, [2]), 15)
        minimum = experience_request("Do you have at least 3 years of machine learning experience?")
        self.assertEqual(duration_answer(minimum, 36, "radio", ["No", "Yes"]), "Yes")
        self.assertIsNone(duration_answer(minimum, 35, "radio", ["No", "Yes"]))
        self.assertIsNone(experience_request("How many years have you had a visa?"))

    def test_no_generated_years(self) -> None:
        bot = LinkedInAnswers("Developer", "deepseek", Mock(), Path("unused-profile"))
        bot.profile = {}
        bot.records = self.rows
        bot.client = Mock()
        with patch("src.panel.linkedin_answers.supported_answer", return_value=None):
            bot.client.invoke.return_value.content = '{"experience":[0,1],"answer":99}'
            # 模型擅自给出年数时，仍保留职责与技能均匹配的 18 个月。
            self.assertEqual(bot(self.question, [], "text"), "1")
            bot.client.invoke.return_value.content = '{"experience":[1]}'
            self.assertEqual(bot(self.question, [], "text"), "2")
            bot.preferences = {"skill_years":{"machine learning": 4}}
            self.assertEqual(bot(self.question, [], "text"), "4")
            self.assertEqual(bot.client.invoke.call_count, 2)

    def test_research_and_model_training_are_not_lost(self) -> None:
        p = profile()
        p["experience_details"][1]["key_responsibilities"] = [{"a": "Fine-tuned language models."}]
        bot = LinkedInAnswers("Developer", "deepseek", Mock(), Path("no-profile"))
        bot.records = build_records(p, date(2026, 1, 1))
        bot.client = Mock()
        self.assertEqual(bot(self.question, [], "text"), "2")
        bot.client.invoke.assert_not_called()
        self.assertEqual(bot("How many years of work experience do you have with Artificial Intelligence (AI)?",
                             ["1 year", "2 years", "3 years"], "select"), "2 years")

    def test_open_ended_dates_and_invalid_periods(self) -> None:
        p = profile()
        row = p["experience_details"][0]
        row["employment_period"] = "01/2024 - Now"
        rows = build_records(p, date(2025, 4, 1))
        self.assertEqual(len(rows[0].months), 15)
        for period in ("10/2027 - Now", "13/2021 - 09/2022", "not dated"):
            row["employment_period"] = period
            self.assertFalse(build_records(p, date(2025, 4, 1))[0].months)
