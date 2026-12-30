"""Fictional time spans. No applications or external calls."""
from datetime import date
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from src.panel.experience import build_records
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
        self.assertEqual([len(r.months) for r in self.rows], [18, 13, 15, 0, 12])

    def test_model_duration_not_recomputed_from_ids(self) -> None:
        bot = LinkedInAnswers("Developer", "deepseek", Mock(), Path("unused-profile"))
        bot.profile = profile()
        bot.client = Mock()
        bot.client.invoke.return_value.content = '{"scope":"close","answer":"4","evidence":[0,1]}'
        with patch("src.panel.linkedin_answers.supplement") as local:
            self.assertEqual(bot(self.question, [], "text"), "4")
            local.assert_not_called()
        self.assertEqual(bot.client.invoke.call_count, 2)

    def test_research_and_model_training_are_passed_to_the_model(self) -> None:
        bot = LinkedInAnswers("Developer", "deepseek", Mock(), Path("no-profile"))
        bot.profile = profile()
        bot.profile["experience_details"][1]["key_responsibilities"] = [{"a": "Fine-tuned language models."}]
        bot.ask = Mock(return_value='{"scope":"close","answer":"B","months":24}')
        self.assertEqual(bot(self.question, ["1 year", "2 years", "3 years"], "select"), "2 years")
        facts = bot.ask.call_args.args[0]["facts"]
        self.assertIn("Fine-tuned language models.", str(facts))
        self.assertIn("research", str(facts))

    def test_open_ended_dates_and_invalid_periods(self) -> None:
        p = profile()
        row = p["experience_details"][0]
        row["employment_period"] = "01/2024 - Now"
        rows = build_records(p, date(2025, 4, 1))
        self.assertEqual(len(rows[0].months), 15)
        for period in ("10/2027 - Now", "13/2021 - 09/2022", "not dated"):
            row["employment_period"] = period
            self.assertFalse(build_records(p, date(2025, 4, 1))[0].months)
