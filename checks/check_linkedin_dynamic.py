"""按控件约束回答，不访问模型和招聘网站。"""
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from src.linkedin.field_spec import FieldSpec
from src.panel.linkedin_answers import LinkedInAnswers


class DynamicTests(TestCase):
    def setUp(self) -> None:
        self.bot = LinkedInAnswers("Engineer", "deepseek", Mock(), Path("no-local-profile"))
        self.bot.profile = {"VisaInHK": {"authorized_now": True},
                            "languages": [{"language": "Mandarin", "proficiency": "Native"}]}
        self.bot.preferences = {"currency": "HKD", "expected_monthly_salary": 12345,
                                "name": {"family": "陳", "given": "小明"},
                                "skill_years": {"ai": 3}, "language_levels": {"english": "Professional"}}
        self.bot.client = Mock()

    def test_local_fields(self) -> None:
        for prompt, answer in [("Full name", "陳小明"), ("First name", "小明"), ("Last name", "陳"),
                               ("English name", None), ("Employer name", None),
                               ("Expected monthly salary (HKD)", "12345"), ("Expected annual salary (USD)", None)]:
            self.assertEqual(self.bot(prompt, [], "text"), answer, prompt)
        self.assertEqual(self.bot("Are you legally authorized to work in 香港特別行政區?", ["Yes","No"], "radio"), "Yes")
        self.assertEqual(self.bot("What is your level of proficiency in 中文?", ["Native or bilingual"], "select"), "Native or bilingual")
        self.assertEqual(self.bot("您的英语水平如何？", ["会话", "专业"], "select"), "专业")
        self.assertIsNone(self.bot("您是否愿意到此工作地点上班？", ["是", "否"], "radio"))
        self.bot.client.invoke.assert_not_called()

    def test_ai_duration_is_delegated(self) -> None:
        self.bot.ask = Mock(return_value='{"scope":"close","answer":"3"}')
        self.assertEqual(self.bot("How many years of work experience do you have with Artificial Intelligence (AI)?",
                                  [], "text"), "3")
        self.assertEqual(self.bot.ask.call_count, 2)

    @patch("src.panel.semantic_answers._facts", return_value=["Built APIs with Flask and SQL."])
    def test_coded_options_and_limits(self, facts: Mock) -> None:
        def choose(kind: str, answer: object, limit: int | None = None) -> object:
            self.bot.client.invoke.return_value.content = json.dumps({"answer": answer, "evidence": [0]})
            return self.bot.answer_field(FieldSpec("Which stack did you use?", kind, ["Flask", "SQL"],
                                                   required=True, max_choices=limit))
        self.assertEqual(choose("radio", "B"), "SQL")
        self.assertEqual(choose("select", "A"), "Flask")
        self.assertIsNone(choose("radio", "AB"))
        self.assertIsNone(choose("radio", "C"))
        self.assertIsNone(choose("checkbox", ["A", "A"]))
        self.assertIsNone(choose("checkbox", ["A", "B"], 1))
        self.assertEqual(choose("checkbox", ["A", "B"], 2), ["Flask", "SQL"])
        payload = json.loads(self.bot.client.invoke.call_args.args[0][1][1])
        self.assertEqual(payload["options"], {"A":"Flask","B":"SQL"})
        self.assertEqual(payload["max_choices"], 2)
        self.assertTrue(payload["required"])

    @patch("src.panel.semantic_answers._facts", return_value=["Built a Flask app."])
    def test_text_and_protected(self, facts: Mock) -> None:
        self.bot.client.invoke.return_value.content = '{"answer":"Built a Flask app.","evidence":[0]}'
        self.assertIsNone(self.bot.answer_field(FieldSpec("Describe your work", "text", [], max_length=7)))
        self.assertEqual(self.bot.answer_field(FieldSpec("What did you build?", "textarea", [])), "Built a Flask app.")
        for prompt in ["Name of your current employer/company?", "Have you ever been employed at Example before?",
                       "Current salary?", "Do you agree to share your data?", "Your full name in English"]:
            self.assertIsNone(self.bot(prompt, [], "text"))
        self.assertEqual(self.bot.client.invoke.call_count, 4)

    def test_amount_guard(self) -> None:
        spec = FieldSpec("Expected monthly salary", "text", [])
        self.assertTrue(spec.accepts_text("32000"))
        for wrong in ("HK$32000", "32,000", "32000.0", "-1", "٣"):
            self.assertFalse(spec.accepts_text(wrong))
