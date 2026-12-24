"""临时库和模拟浏览器验证优先重试，不启动真实申请。"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from checks.check_panel import job, PLAN, passing_screen
from src.panel import pipeline
from src.panel.apply import Review
from src.panel.browser import Listing
from src.panel.config import Plan
from src.panel.runner import Task, Stopped
from src.panel.screening import Decision
from src.preparation.history import JobHistory


class RetryTests(TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = JobHistory(self.root / "jobs.db")
        self.plan = Plan.parse(dict(PLAN, platform="linkedin", hours=168, target=1, submit=True))
        self.now = datetime.now(timezone.utc)
        for key in ("1", "2", "3", "4", "5"):
            card = job(key)
            card.platform = "linkedin"
            card.link = f"https://www.linkedin.com/jobs/view/{key}/"
            card.apply_method = "Easy Apply"
            self.db.save([card], "browser-detail")
        pick = patch.object(pipeline, "select_resume", return_value=("AI", "fixture"))
        pick.start()
        self.addCleanup(pick.stop)

    def test_retry_age_is_not_publication_age(self) -> None:
        from src.panel.retries import RetryQueue
        queue = RetryQueue(self.db)
        queue.schedule("1", Decision(8, "test", "engineering", "Agent"), self.now)
        self.assertEqual(queue.pending(self.now)[0].decision.resume, "Agent")
        self.assertLess(queue.publication_deadline("1", 24), self.now)
        self.assertGreater(queue.publication_deadline("1", 168), self.now)
        self.assertIsNone(queue.publication_deadline("99", 168))

    def test_priority_expiry_lock_and_attempt_limit(self) -> None:
        from src.panel.retries import RetryQueue
        queue = RetryQueue(self.db)
        for key, score in [("1", 7), ("2", 9), ("3", 10), ("4", 9), ("5", 10)]:
            when = self.now - timedelta(days=8 if key == "3" else 1)
            queue.schedule(key, Decision(score, "pass", "engineering"), when)
        for key in ("4", "5"):
            self.assertTrue(self.db.reserve("linkedin", key, 50))
        self.db.resolve("linkedin", "5", True)
        self.assertEqual([r.key for r in queue.pending(self.now)], ["2", "1"])
        for task_id in ("a", "b", "c"):
            self.assertTrue(queue.claim("2", task_id))
            self.assertFalse(queue.claim("2", task_id))
        self.assertFalse(queue.claim("2", "d"))
        queue.close("1")
        self.assertFalse(RetryQueue(self.db).pending(self.now))

    def test_prior_upload_timeout_is_retried_before_new_search(self) -> None:
        folder = self.root / "screening"
        folder.mkdir()
        run = "a" * 32
        rows = [dict(job_id=key, task_id=run, platform="linkedin", passed=True, score=9,
                     time=self.now.isoformat(), category="engineering", resume="AI") for key in ["1","2"]]
        reasons = ["LinkedIn 上传后核验简历 · 等待超时，未确认页面已就绪", "LinkedIn 审阅页 · 未获得本次提交确认，未发送"]
        (folder / (run + ".jsonl")).write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
        (folder / (run + ".followup.jsonl")).write_text("\n".join(
            json.dumps(dict(job_id=str(n), reason=reason)) for n, reason in enumerate(reasons, 1)), encoding="utf8")
        with patch.object(pipeline, "DEFAULT_HISTORY", self.db.path), patch.object(pipeline, "Screen"), \
                patch.object(pipeline.browser, "open_browser"), \
                patch.object(pipeline.browser, "listing", return_value=Listing([])) as listing, \
                patch("src.panel.apply.send", return_value="SUCCESS") as send:
            task = Task(self.plan, pipeline.cycle)
            task.run()
            self.assertEqual(task.counts["sent"], 1, task.snapshot())
            self.assertEqual(send.call_args.args[2].get_platform_data("job_id"), "1")
            listing.assert_not_called()
            Task(self.plan, pipeline.cycle).run()
            send.assert_called_once()
            self.assertTrue(listing.called)

    def test_real_cycle_queues_only_technical_failures(self) -> None:
        card = self.db.get("linkedin", "1")
        with patch.object(pipeline, "DEFAULT_HISTORY", self.db.path), \
                patch.object(pipeline, "Screen", return_value=passing_screen()), \
                patch.object(pipeline.browser, "open_browser"), patch.object(pipeline.browser, "inspect_page"), \
                patch.object(pipeline.browser, "detail", return_value=card), \
                patch.object(pipeline.browser, "listing", side_effect=[Listing([card], True), Listing([]), Listing([]), Listing([]), Listing([]), Listing([])]), \
                patch("src.panel.apply.send", side_effect=[Review("timeout", retryable=True), Review("missing")]) as send:
            for _ in range(3):
                task = Task(self.plan, pipeline.cycle)
                task.run()
                self.assertEqual(task.state, "done", task.snapshot())
            self.assertEqual(send.call_count, 2)

    def test_pacing_is_scoped_and_cancellable(self) -> None:
        from src.utils.interaction import pacing, before_action
        task = Task(self.plan, pipeline.cycle)
        with patch.object(task.cancel, "wait", return_value=False) as wait:
            before_action()
            wait.assert_not_called()
            with pacing(task.cancel, task.check):
                before_action()
                self.assertTrue(1 <= wait.call_args.args[0] <= 2)
                task.stop()
                with self.assertRaises(Stopped):
                    before_action()
            before_action()
            wait.assert_called_once()
