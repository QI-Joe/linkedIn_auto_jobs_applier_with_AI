"""在评分与平台之间注入故障，确保有异常的草稿不会进入表单。"""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from checks.check_panel import FULL_PLAN, job, passing_screen
from src.jobsdb.text_application import DocumentCheck
from src.panel import pipeline
from src.panel.apply import Review, jobsdb
from src.panel.config import Plan
from src.panel.runner import Pause, Stopped, Task
from src.panel.screening import Decision
from src.preparation.history import JobHistory


class JobsDBPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.db = JobHistory(self.folder / "test.db")
        self.task = Task(Plan.parse(FULL_PLAN), pipeline.cycle)
        self.task.audit_path = self.folder / "decisions.jsonl"
        self.screen = passing_screen()
        self.driver = Mock()
        self.prepare = Mock(return_value="created")
        self.send = Mock(return_value="SUCCESS")
        for change in (
            patch.object(pipeline.browser, "detail", side_effect=lambda driver, task, page, card: card),
            patch("src.panel.pipeline.select_resume", return_value=("AI", "sample")),
            patch("src.harness.application.ensure_materials", self.prepare),
            patch("src.panel.apply.send", self.send),
        ):
            change.start()
            self.addCleanup(change.stop)

    def process(self, key: str = "1") -> None:
        pipeline.process(self.task, self.driver, self.db, self.screen, 1, job(key), datetime.now(timezone.utc))

    def test_review_does_not_render_and_conflict_is_per_job(self) -> None:
        passed = self.screen.evaluate.return_value
        self.screen.evaluate.side_effect = [Decision(None, "待确认", "other", action="review"), passed, passed]
        self.prepare.side_effect = [DocumentCheck("本机材料已变化"), "created"]
        for key in ("1", "2", "3"):
            self.process(key)
        self.assertEqual(self.prepare.call_count, 2)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[2].get_platform_data("job_id"), "3")
        self.assertEqual(set(self.task.followups), {"1", "2"})
        self.assertEqual((self.task.counts["review"], self.task.counts["sent"]), (2, 1))

    def test_stopping_while_rendering_does_not_send(self) -> None:
        self.prepare.side_effect = lambda *args: self.task.stop() or "created"
        with self.assertRaises(Stopped):
            self.process()
        self.send.assert_not_called()

    def test_draft_target_only_counts_verified_packages(self) -> None:
        self.task = Task(Plan.parse(dict(FULL_PLAN, submit=False, target=1)), pipeline.cycle)
        self.prepare.side_effect = [DocumentCheck("材料不完整"), "reused"]
        self.process("1")
        self.assertFalse(self.task.complete())
        self.process("2")
        self.assertTrue(self.task.complete())
        self.assertEqual(self.task.counts["matched"], 1)
        self.send.assert_not_called()

    def test_outage_pauses_without_disclosing_payload(self) -> None:
        self.prepare.side_effect = RuntimeError("do-not-print")
        with self.assertRaises(Pause) as problem:
            self.process()
        self.assertNotIn("do-not-print", str(problem.exception))
        self.send.assert_not_called()
        self.assertFalse(self.task.seen)

    def test_positive_score_alone_is_not_a_verdict(self) -> None:
        self.screen.evaluate.return_value = Decision(10, "high", "engineering")
        with self.assertRaisesRegex(Pause, "双轮"):
            self.process()
        self.prepare.assert_not_called()
        self.send.assert_not_called()

    def test_changed_description_between_generation_and_form(self) -> None:
        other = job("1")
        other.description += " New requirements."
        resume = self.folder / "sample.pdf"
        resume.write_bytes(b"sample fixture")
        with patch("src.panel.apply.job_documents", return_value=(resume, "sample")), \
                patch.object(pipeline.browser, "inspect_page"), \
                patch.object(pipeline.browser, "read_detail", return_value=other), \
                patch("src.panel.apply.open_draft") as open_form:
            result = jobsdb(self.driver, self.db, job("1"), self.task.check, self.task, "AI")
            self.assertIsInstance(result, Review)
            open_form.assert_not_called()
