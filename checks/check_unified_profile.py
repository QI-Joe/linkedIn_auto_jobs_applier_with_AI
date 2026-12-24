"""只使用虚构履历和模拟表单，不访问网站或语言模型。"""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import yaml

from src.linkedin.questions import Question, complete_step, plan_fields
from src.panel.answers import months_by_topic
from src.panel.linkedin_answers import LinkedInAnswers
from src.panel.profile_answers import jobsdb_answers, postgraduate_enrolled


class UnifiedProfileTests(TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.path = self.directory / "plain_text_resume.yaml"
        self.question = "How many years’ experience do you have as a Backend Engineer?"
        self.form = [{"question": self.question, "type": "select", "options": ["1 year", "2 years", "9 years"]}]
        self.data = {
            "experience_details": [
                {"position": "AI Engineering", "employment_period": "01/2022 - 03/2024",
                 "skills_acquired": ["Backend engineering", "Python"]},
                {"position": "Backend Engineer", "employment_period": "03/2023 - 02/2024"}],
            "postgraduate_enrolled": False,
            "application_preferences": {"currency": "HKD", "expected_monthly_salary": 12345},
            "confirmed_answers": {self.question: "9 years"},
            "availability": {"notice_period": "Within two weeks"},
            "VisaInHK": {"authorized_now": True},
        }
        self.path.write_text(yaml.safe_dump(self.data), encoding="utf-8")
        for name in ("backup.yaml", "panel_answers.json", "preferences.json", "experience.json"):
            (self.directory / name).write_text("{{invalid", encoding="utf-8")

    def test_legacy_cli_uses_profile_snapshot(self) -> None:
        from src.utils.simplifed_gpt import SimplifedGPT
        bot = SimplifedGPT.__new__(SimplifedGPT)
        bot.set_job_application_profile(self.data)
        reply = bot.standard_simplified_profile_chain(
            {"Question": self.question, "options": {"A": "1 year", "B": "2 years", "C": "9 years"}})
        self.assertEqual(reply, ["B"])
        with self.assertRaises(ValueError):
            bot.standard_simplified_profile_chain({"Question": "Unknown", "options": {"A": "Yes"}})

    def test_hk_open_text_salary_and_notice(self) -> None:
        bot = LinkedInAnswers("Engineer", "mock", Mock(), self.path, location="Hong Kong")
        bot.client = Mock()
        self.assertEqual(bot("What's your expected salary? Is It negotiable?", [], "text"),
                         "12345")
        self.assertEqual(bot("What's your notice period?", [], "text"), "Within two weeks")
        self.assertIsNone(bot("What's your current salary?", [], "text"))
        bot.client.invoke.assert_not_called()

    def test_application_delivery_domains(self) -> None:
        self.data["application_preferences"].update(infer_related_skills=True)
        self.data["experience_details"][0]["key_responsibilities"] = [
            "Restructured an application backend using message queues. Deployed the model."]
        self.path.write_text(yaml.safe_dump(self.data), encoding="utf-8")
        form = [dict(question=f"How many years of {topic} experience do you have?",
                     type="select", options=["1 year", "2 years"]) for topic in
                ("Systems Engineering", "Software Implementation")]
        form.append(dict(question="Do you have Product Engineering experience?",
                         type="radio", options=["Yes", "No"]))
        self.assertEqual(list(jobsdb_answers(form, self.directory).values()), ["2 years", "2 years", "Yes"])

    def test_both_platforms_use_only_the_yaml(self) -> None:
        bot = LinkedInAnswers("Developer", "mock", Mock(), self.path)
        bot.client = Mock()
        self.assertFalse(postgraduate_enrolled(self.directory))
        self.assertEqual(bot("Expected monthly salary", [], "text"), "12345")
        self.assertEqual(bot("Are you legally authorized to work in Hong Kong?", ["Yes", "No"], "radio"), "Yes")
        self.assertEqual(bot("Are you currently a postgraduate student?", ["Yes", "No"], "radio"), "No")
        self.assertEqual(bot("What is your notice period?", [], "text"), "Within two weeks")
        self.assertEqual(bot(self.question, [], "text"), "2")
        bot.client.invoke.assert_not_called()
        self.assertEqual(jobsdb_answers(self.form, self.directory), {self.question: "2 years"})
        self.data["experience_details"] = []
        self.path.write_text(yaml.safe_dump(self.data), encoding="utf-8")
        self.assertEqual(jobsdb_answers(self.form, self.directory), {})

    def test_evidence_and_hk_commute(self) -> None:
        self.data["application_preferences"].update(hong_kong_onsite=True, infer_related_skills=True)
        self.data["experience_details"][0]["skills_acquired"].append("LSTM")
        self.path.write_text(yaml.safe_dump(self.data), encoding="utf-8")
        bot = LinkedInAnswers("Engineer", "mock", Mock(), self.path, location="Hong Kong (On-site)")
        bot.client = Mock()
        self.assertEqual(bot("您是否愿意到此工作地点上班？", ["是", "否"], "radio"), "是")
        self.assertEqual(bot("您目前有多少年工程师工作经验？", [], "text"), "2")
        self.assertEqual(bot("Do you have experience with deep learning?", ["Yes", "No"], "radio"), "Yes")
        self.assertEqual(bot("Do you have experience with Java?", ["Yes", "No"], "radio"), "No")
        bot.client.invoke.assert_not_called()

    def test_engineering_is_counted_even_without_model(self) -> None:
        bot = LinkedInAnswers("AI Engineer", "mock", Mock(), self.path)
        bot.client = Mock()
        question = "How many years of Engineering experience do you currently have?"
        self.assertEqual(bot(question, [], "text"), "2")
        bot.client.invoke.assert_not_called()
        form = [{"question": question, "type": "text", "options": []}]
        self.assertEqual(jobsdb_answers(form, self.directory), {question: "2"})

    def test_open_ended_roles_and_invalid_periods(self) -> None:
        rows = [
            {"position": "AI Engineering", "employment_period": "8/2025 – Now",
             "skills_acquired": ["Backend engineering"]},
            {"position": "Software Engineer Intern", "employment_period": "07/2025 - 09/2025"},
            {"position": "Software Engineer", "employment_period": "10/2025 - Present"},
            {"position": "Software Engineer", "employment_period": "11/2025 - 01/2099"},
            {"position": "Backend Engineer", "employment_period": "13/2024 - 08/2025"},
            {"position": "AI Engineer", "employment_period": None}]
        months = months_by_topic(rows, date(2026, 12, 1))
        self.assertEqual(months["ai engineer"], 16)
        self.assertEqual(months["backend engineer"], 16)
        self.assertEqual(months["software engineer"], 17)
        self.assertNotIn("full-time software engineer", months)

    def test_explicit_skills_and_notice_share_one_source(self) -> None:
        self.data["application_preferences"]["skill_years"] = {"python": 3}
        self.path.write_text(yaml.safe_dump(self.data), encoding="utf-8")
        bot = LinkedInAnswers("Developer", "mock", Mock(), self.path)
        bot.client = Mock()
        queries = [
            ("How many years of experience do you have with Python?", ["1 year", "3 years"], "3 years"),
            ("How much notice are you required to give your current employer?", ["Immediately", "2 weeks"], "2 weeks"),
            ("Are you currently a postgraduate student?", ["Yes", "No"], "No"),
        ]
        for title, options, answer in queries:
            form = [{"question": title, "type": "select", "options": options}]
            self.assertEqual(jobsdb_answers(form, self.directory), {title: answer})
            self.assertEqual(bot(title, options, "select"), answer)
        bot.client.invoke.assert_not_called()

    def test_old_answers_do_not_override_fresh_values(self) -> None:
        letter = Mock(return_value="Hello,\n\nExample.\nRegards.")
        bot = LinkedInAnswers("Developer", "mock", Mock(), self.path, letter=letter)
        field = Mock()
        field.get_attribute.return_value = None
        field.parent.execute_script.return_value = True
        cover = Question("Cover letter (optional)", "textarea", field, [], [])
        years = Question(self.question, "select", field, self.form[0]["options"], [])
        errors = []
        cached = {cover.title: "Previous letter", years.title: "9 years"}
        planned = plan_fields(Mock(), [cover, years], cached, bot, errors, None)
        self.assertEqual(errors, [])
        self.assertEqual(planned, [(cover, letter.return_value), (years, "2 years")])
        letter.assert_called_once_with()
        for char in ("\r", "\t", "\ue007", "\x00"):
            self.assertFalse(cover.valid("Good" + char + "bad"))
        self.assertFalse(Question("Name", "text", field, [], []).valid("a\nb"))
        self.assertIsNone(bot("Do you have a cover letter?", [], "textarea"))
        self.assertIsNone(bot("Cover letter", [], "text"))
        letter.assert_called_once_with()
        field.get_attribute.return_value = "5"
        self.assertFalse(plan_fields(Mock(), [cover], cached, bot, errors, None))
        self.assertTrue(errors)

    @patch("src.linkedin.scraper.resume_rows", return_value=[])
    @patch("src.linkedin.questions.field_prompt", return_value="Paste your cover letter here")
    def test_letter_alongside_resume(self, prompt: Mock, rows: Mock) -> None:
        letter = Mock(return_value="Dear team,\n\nExample.")
        bot = LinkedInAnswers("Developer", "mock", Mock(), self.path, letter=letter)
        dialog, field = Mock(), Mock()
        attrs = {"type": "textarea", "value": ""}
        dialog.find_elements.return_value = [field]
        field.get_attribute.side_effect = attrs.get
        field.send_keys.side_effect = lambda text: attrs.update(value=text)
        with patch("src.linkedin.questions.before_action"):
            self.assertTrue(complete_step(dialog, {}, True, bot))
        self.assertEqual(attrs["value"], letter.return_value)
        letter.assert_called_once_with()

    @patch("src.linkedin.scraper.resume_rows", return_value=[])
    @patch("src.panel.linkedin_answers.supplement", return_value="Built AI services.")
    def test_resume_summary_portfolio_and_letter(self, summary: Mock, rows: Mock) -> None:
        self.data["personal_information"] = {"github": "https://github.com/example"}
        self.path.write_text(yaml.safe_dump(self.data), encoding="utf-8")
        bot = LinkedInAnswers("AI Engineer", "mock", Mock(), self.path, letter=lambda: "Dear team,\nHello.")
        dialog = Mock()
        fields = []
        for title in ("Summary", "Add your portfolio link", "Cover letter"):
            field = Mock()
            attrs = {"type": "textarea", "value": "", "aria-label": title}
            field.get_attribute.side_effect = attrs.get
            field.send_keys.side_effect = lambda value, data=attrs: data.update(value=value)
            fields.append(field)
        dialog.find_elements.return_value = fields
        with patch("src.linkedin.questions.before_action"), \
             patch("src.linkedin.questions.field_prompt", side_effect=lambda d, f: f.get_attribute("aria-label")):
            self.assertTrue(complete_step(dialog, {}, True, bot))
            self.assertEqual([f.get_attribute("value") for f in fields],
                             ["Built AI services.", "https://github.com/example", "Dear team,\nHello."])
            summary.assert_called_once()
            unknown = Mock()
            unknown.get_attribute.side_effect = {"type": "textarea", "aria-label": "I consent"}.get
            fields.append(unknown)
            self.assertFalse(complete_step(dialog, {}, True, bot))
            unknown.send_keys.assert_not_called()
