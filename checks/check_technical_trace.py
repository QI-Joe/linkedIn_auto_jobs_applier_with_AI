"""雇主技术题回归。只使用模拟模型、临时日志和虚构资料。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.harness.router import TemporaryFailure
from src.linkedin.field_spec import FieldSpec
from src.panel.answer_trace import file_trace
from src.panel.apply import missing_questions
from src.panel.experience_review import decide
from src.panel.linkedin_answers import LinkedInAnswers
from src.panel.profile_answers import jobsdb_answers
from src.panel.semantic_answers import semantic_answer


QUESTION = "Do you have experience using Microsoft Power Platform?"
EMPTY = '{"answer":null,"evidence":[]}'
NO = '{"answer":"B","basis":"unlisted_tool","evidence":[]}'
YES = '{"answer":"A","basis":"supported","evidence":[0]}'


class TraceTests(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.profile = dict(answer_policy="broad", application_preferences={"infer_related_skills": True},
                            personal_information={"name": "Morgan"},
                            projects=[{"description": "Built a toy automation service."}])
        self.events = []
        self.options = ["Yes", "No"]

    def resolve(self, replies: list, question: str = QUESTION) -> str | list[str] | None:
        return semantic_answer(self.profile, question, self.options, "radio",
                               Mock(side_effect=replies), trace=self.events.append)

    def test_jobsdb_repeated_null_and_reordered_options(self) -> None:
        for kind in ("select", "radio"):
            for options, code in [(self.options, "B"), (self.options[::-1], "A")]:
                form = [dict(question=QUESTION, options=options, type=kind)]
                log = file_trace(kind + code, "jobsdb", "96704728", "mock", directory=self.dir)
                ask = Mock(side_effect=[EMPTY, EMPTY, NO.replace('"B"', json.dumps(code))])
                with patch("src.panel.profile_answers.load_profile", return_value=self.profile):
                    answers = jobsdb_answers(form, ask=ask, trace=log)
                self.assertIsNone(missing_questions(form, answers))
                self.assertEqual(answers[QUESTION], "No")
                self.assertTrue(ask.call_args.args[1]["final_attempt"])
                self.assertTrue(ask.call_args.args[1]["allow_absent_tool_no"])
                path = self.dir / (kind + code + ".jsonl")
                rows = [json.loads(line) for line in path.read_text("utf8").splitlines()]
                self.assertEqual(len({r["trace_id"] for r in rows}), 1)
                self.assertEqual([r["validation"] for r in rows[:-1]], ["rejected", "rejected", "accepted"])
                self.assertIsNone(rows[0]["response"]["answer"])
                self.assertEqual(rows[2]["response"]["answer"], code)
                self.assertEqual(rows[-1]["selected_round"], 3)
                self.assertEqual(rows[-1]["value"], "No")
                self.assertNotIn("toy automation", str(rows))

    def test_linkedin_no_tool_dictionary_or_silent_review_loss(self) -> None:
        bot = LinkedInAnswers("Engineer", "mock", Mock(), self.dir, trace=self.events.append)
        bot.profile = self.profile
        bot.ask = Mock(side_effect=[NO, EMPTY, TemporaryFailure("private diagnostic")])
        self.assertEqual(bot("Have you tried Contoso Cloud Widgets?", self.options, "radio"), "No")
        self.assertEqual(self.events[-1]["selected_round"], 1)
        self.assertEqual(self.events[-1]["reason"], "retained_valid_answer")
        self.assertEqual(self.events[2]["error"], "TemporaryFailure")
        self.assertNotIn("private diagnostic", str(self.events))

    def test_ai_can_correct_a_spurious_yes_on_review(self) -> None:
        self.assertEqual(self.resolve([YES, NO]), "No")
        self.assertEqual(self.events[-1]["selected_round"], 2)
        self.assertEqual(self.events[0]["value"], "Yes")
        self.assertEqual(self.events[1]["value"], "No")

    def test_explicit_withdrawal_invalidates_an_unfounded_answer(self) -> None:
        withdrawn = '{"answer":null,"evidence":[],"basis":"unsupported"}'
        self.assertIsNone(self.resolve([YES, withdrawn, EMPTY]))
        self.assertIn("withdrew", self.events[1]["error"])
        self.assertEqual(self.resolve([YES, withdrawn, NO]), "No")

    def test_authorized_negative_must_be_negative_and_distinct(self) -> None:
        invalid = NO.replace('"B"', '"A"')
        self.assertEqual(self.resolve([invalid, NO, NO]), "No")
        self.assertIn("negative", self.events[0]["error"])
        self.profile["application_preferences"]["infer_related_skills"] = False
        self.assertIsNone(self.resolve([NO, NO, NO]))
        self.assertEqual(self.events[-1]["status"], "needs_confirmation")

    def test_no_unknown_to_no_or_identifier_leak(self) -> None:
        self.assertIsNone(self.resolve([EMPTY, EMPTY, EMPTY], "Have you managed a team?"))
        self.assertEqual(self.events[-1]["status"], "needs_confirmation")
        self.assertEqual(self.events[2]["phase"], "final_check")
        ask = Mock(return_value='{"answer":"Email Morgan at me@example.org", "evidence":[0]}')
        self.assertIsNone(semantic_answer(self.profile, "Describe your work", [], "text", ask,
                                          trace=self.events.append))
        self.assertNotIn("Morgan", str(self.events))
        self.assertNotIn("example.org", str(self.events))
        self.assertIn("[redacted]", str(self.events))
        count = len(self.events)
        self.assertIsNone(self.resolve([], "What is your salary?"))
        self.assertEqual(len(self.events), count)

    def test_duration_independent_rounds_logged(self) -> None:
        spec = FieldSpec("How many years of automation experience?", "number", [])
        ask = Mock(side_effect=['{"scope":"close","answer":3}', '{"scope":"close","answer":2}'])
        self.assertEqual(decide(self.profile, spec, ask, audit=self.events.append)[0], "3")
        self.assertEqual([r["value"] for r in self.events], ["3", "2", "3"])
        self.assertEqual(self.events[-1]["selected_round"], 1)
