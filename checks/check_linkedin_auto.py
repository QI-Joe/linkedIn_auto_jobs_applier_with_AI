"""仅模拟审阅回调和成功回执，禁止调用浏览器和在线模型。"""
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from src.panel import apply
from src.panel.config import Plan
from src.panel.runner import Stopped, Task
from src.panel.screening import Decision
from src.utils.job import Job


class LinkedInAuto(TestCase):
    def setUp(self) -> None:
        self.data = dict(platform="linkedin", submit=True, hours=24, target=1, keywords=["AI Engineer"])
        self.task = Task(Plan.parse(dict(self.data, auto_confirm=True)), Mock())
        self.job = Job("AI Engineer", "Example", "HK", "https://www.linkedin.com/jobs/view/123", "Easy Apply")
        self.job.set_platform_data("job_id", "123")
        self.task.explain(self.job, Decision(8, "匹配", "engineering", "AI"))

    def test_scope_and_type(self) -> None:
        self.assertFalse(Plan.parse(self.data).auto_confirm)
        self.assertTrue(self.task.plan.auto_confirm)
        for value in ("true", 1, None):
            with self.assertRaises(ValueError):
                Plan.parse(dict(self.data, auto_confirm=value))
        with self.assertRaises(ValueError):
            Plan.parse(dict(self.data, submit=False, auto_confirm=True))
        with self.assertRaises(ValueError):
            Plan.parse(dict(self.data, platform="jobsdb", model="harness", draft=True, auto_confirm=True))

    def trace(self) -> apply.ReviewTrace:
        with patch.object(apply, "LinkedInAnswers"), patch.object(apply, "load_answers"), \
                patch.object(apply, "resume_source", return_value=Path("sample.pdf")), \
                patch.object(apply, "digest", return_value="sample"), patch.object(apply, "UploadRecord"), \
                patch.object(apply, "review", return_value="NEEDS_REVIEW") as review:
            db = Mock(path=Path("sample.sqlite3"))
            result = apply.linkedin(Mock(), db, self.job, self.task.check, self.task, "AI")
            self.assertIsInstance(result, apply.Review)
            self.assertEqual(review.call_args.kwargs["before_submit"], self.task.check)
            return review.call_args.kwargs["trace"]

    def test_default_waits_for_manual_confirmation(self) -> None:
        self.task.plan = Plan.parse(self.data)
        with patch.object(self.task, "confirm_submission", return_value=False) as ask:
            self.assertFalse(self.trace().confirm())
            ask.assert_called_once()

    def test_auto_requires_match_and_remaining_target(self) -> None:
        with patch.object(self.task, "confirm_submission", side_effect=AssertionError):
            trace = self.trace()
            self.assertTrue(trace.confirm())
            self.assertEqual(self.task.counts["sent"], 0)
            self.task.scores["123"] = Decision(9, "另一版本", "engineering", "Software")
            self.assertFalse(trace.confirm())
            self.task.scores["123"] = Decision(2, "未通过", "engineering", "AI")
            self.assertFalse(trace.confirm())
            self.task.scores["123"] = Decision(8, "匹配", "engineering", "AI")
            self.task.record("456", "sent")
            self.assertFalse(trace.confirm())

    def test_cancel_after_review(self) -> None:
        trace = self.trace()
        self.task.stop()
        with self.assertRaises(Stopped):
            trace.confirm()

    def test_archive_only_for_success(self) -> None:
        self.task.preview = Mock()
        driver = Mock()
        with patch.object(apply, "linkedin", side_effect=["SKIPPED", "SUCCESS"]), \
                patch.object(apply, "dismiss_receipt", return_value="已关闭"):
            for expected in ("SKIPPED", "SUCCESS"):
                result = apply.send(driver, Mock(), self.job, self.task.check, self.task, "AI")
                self.assertEqual(result, expected)
                if expected == "SKIPPED":
                    self.task.preview.archive.assert_not_called()
        self.task.preview.archive.assert_called_once_with(driver, self.task.id, "123", "receipt")
