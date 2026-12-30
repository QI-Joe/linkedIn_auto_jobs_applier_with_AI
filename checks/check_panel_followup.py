"""回归误拦截、申请入口、求职信及未回答问题。"""
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from lxml import html

from checks.check_panel import FULL_PLAN, job, passing_screen
from src.jobsdb.preparation import parse_detail
from src.panel import pipeline
from src.panel.apply import missing_questions, Review
from src.panel.config import Plan
from src.panel.documents import LetterCheckError, validate_letter
from src.panel.models import screening_prompt
from src.panel.runner import Task
from src.panel.screening import assess_reply, local_reason
from src.preparation.history import JobHistory


class PanelFollowupTests(TestCase):
    def test_management_titles_and_duties_reach_the_model(self) -> None:
        card = job("1")
        card.description = "Mentor senior engineers. Own the technical architecture for ML APIs."
        for title in ("AI Solution Architect", "Tech Lead", "Lead Engineer", "AI Agent Engineer"):
            card.title = title
            self.assertFalse(local_reason(card))
        card.description = "Manage a team of ten people and deliver software."
        self.assertFalse(local_reason(card))
        card.title = "AI Engineering Manager"
        self.assertFalse(local_reason(card))
        card.title = "HR Manager"
        self.assertFalse(local_reason(card))

    def test_language_risk_visible(self) -> None:
        card = job("1")
        card.description = "Build AI applications. Cantonese required, English working proficiency."
        self.assertFalse(local_reason(card))
        decision = assess_reply(card, '{"category":"engineering","reason":"Python API","score":8}')
        self.assertTrue(decision.passed)
        self.assertIn("粤语", decision.reason)

    def test_enrollment_is_explicit(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "plain_text_resume.yaml"
            facts = "projects: [{description: Built an event pipeline for service monitoring}]\n"
            path.write_text(facts)
            base = screening_prompt(path)
            path.write_text(facts + "postgraduate_enrolled: true\nname: private name")
            prompt = screening_prompt(path)
            self.assertIn("currently enrolled", prompt)
            self.assertIn("event pipeline", prompt)
            self.assertNotIn("private name", prompt)
            path.write_text(facts + "postgraduate_enrolled: false")
            self.assertEqual(screening_prompt(path), base)
            path.write_text(facts + 'postgraduate_enrolled: "true"')
            with self.assertRaises(ValueError):
                screening_prompt(path)

    def test_apply_is_external_even_with_internal_href(self) -> None:
        for label, expected in [("Apply\u2060", "External"), ("Quick apply", "Quick Apply"),
                                ("Quick\u00a0apply", "Quick Apply"), ("", "Unknown")]:
            markup = html.fromstring(f"""<div>
              <h1 data-automation="job-detail-title">Engineer</h1>
              <div data-automation="advertiser-name">Company</div>
              <div data-automation="jobAdDetails">Description</div>
              <a data-automation="job-detail-apply" href="/job/1/apply">{label}</a></div>""")
            self.assertEqual(parse_detail(markup, "1").apply_method, expected)
            with self.assertRaises(ValueError):
                parse_detail(markup, "2")

    @patch("src.panel.documents.PdfReader")
    def test_pdf_compatibility_is_not_fuzzy_matching(self, reader: MagicMock) -> None:
        card = job("1")
        card.title = "智能體開發工程師（大模型）"
        page = MagicMock()
        reader.return_value.pages = [page]
        page.extract_text.return_value = "智能體開發⼯程師（⼤模型） position at Demo"
        validate_letter(Path("test.pdf"), card)
        for invalid in ("智能體開發工程師（小模型） Demo", card.title + " other", card.title + " Demo [[title]]"):
            page.extract_text.return_value = invalid
            with self.assertRaises(LetterCheckError):
                validate_letter(Path("test.pdf"), card)
        reader.return_value.pages = [page, page]
        with self.assertRaises(LetterCheckError):
            validate_letter(Path("test.pdf"), card)

    def test_pending_question_never_includes_answer(self) -> None:
        questions = [dict(question="Answered?"), dict(question="Availability?")]
        review = missing_questions(questions, {"Answered?": "Private"})
        self.assertIn("Availability?", review.reason)
        self.assertNotIn("Private", review.reason)
        self.assertNotIn("Answered?", review.reason)
        self.assertIsNone(missing_questions(questions, {"Answered?": "X", "Availability?": "Y"}))

    def test_followup_does_not_submit_or_follow_untrusted_urls(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(pipeline.browser, "detail") as detail, \
                patch("src.panel.pipeline.select_resume", return_value=("AI", "sample")), \
                patch("src.harness.application.ensure_materials", return_value="reused"), \
                patch.object(pipeline.browser, "inspect_page"), patch("src.panel.apply.send") as send:
            task = Task(Plan.parse(FULL_PLAN), pipeline.cycle)
            task.audit_path = Path(tmp) / "audit.jsonl"
            history = JobHistory(Path(tmp) / "db")
            detail.side_effect = lambda d, t, p, card: card
            send.side_effect = [Review("雇主问题待确认 · Years?"), LetterCheckError("求职信职位不符")]
            for key in ["1", "2", "3"]:
                card = job(key)
                if key == "1":
                    card.link = "https://untrusted.invalid/"
                    card.apply_method = "External"
                pipeline.process(task, MagicMock(), history, passing_screen(), 1, card, datetime.now(timezone.utc))
            self.assertEqual(send.call_count, 2)
            self.assertEqual(task.counts["sent"], 0)
            self.assertEqual(task.counts["review"], 2)
            items = task.snapshot()["followups"]
            self.assertEqual(items[0]["url"], "https://hk.jobsdb.com/job/1")
            self.assertIn("Years?", items[1]["reason"])
            self.assertIn("求职信", items[2]["reason"])
            lines = task.audit_path.with_suffix(".followup.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual([json.loads(line) for line in lines], items)
