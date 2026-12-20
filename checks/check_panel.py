"""不连接招聘网站，不需要模型密钥，不发送申请。"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from src.panel import pipeline
from src.panel.browser import inspect_page
from src.panel.config import Plan
from src.panel.runner import Engine, Pause, Stopped, Task
from src.panel.search import address, expiry
from src.panel.server import Server
from src.preparation.history import JobHistory
from src.utils.job import Job
from src.utils.utils import chromeBrowserOptions

PLAN = dict(platform="jobsdb", keywords=["AI engineering", "software engineering"], hours=336,
            target=2, submit=True)


def job(key: str) -> Job:
    return Job("AI Engineer", "Demo", "Hong Kong", "https://hk.jobsdb.com/job/" + key,
               "Quick Apply", "jobsdb", description="Python for LLM services and AI infrastructure.",
               date_posted="2d ago", platform_specific_data={"job_id": key})


class PanelTests(unittest.TestCase):
    def test_filters(self) -> None:
        self.assertEqual(address(Plan.parse(PLAN), PLAN["keywords"][0], 2),
                         "https://hk.jobsdb.com/ai-engineering-jobs?daterange=14&page=2")
        li = Plan.parse(dict(PLAN, platform="linkedin", hours=1))
        keyword = '("AI Engineer" OR "ML Engineer") AND Python NOT Manager'
        query = parse_qs(urlsplit(address(li, keyword, 2)).query)
        self.assertEqual(query["keywords"], [keyword])
        self.assertEqual(query["f_TPR"], ["r3600"])
        self.assertEqual(query["start"], ["25"])
        self.assertEqual(li.model, "deepseek")
        for invalid in (dict(hours=1), dict(submit="true"), dict(target=True), dict(keywords=[]),
                        dict(keywords=[""]), dict(model="custom"), dict(target=51)):
            with self.assertRaises(ValueError):
                Plan.parse({**PLAN, **invalid})

    def test_time(self) -> None:
        now = datetime.now(timezone.utc)
        self.assertGreater(expiry("13d ago•Viewed", 336, now), now)
        self.assertLessEqual(expiry("14 days ago", 336, now), now)
        self.assertGreater(expiry("Posted 23 minutes ago", 1, now), now)
        self.assertLessEqual(expiry("1 hour ago", 1, now), now)
        self.assertIsNone(expiry("Promoted", 1, now))
        self.assertIsNone(expiry("2026-10-01", 1, now))
        self.assertEqual(expiry((now - timedelta(minutes=58)).isoformat(), 1, now), now + timedelta(minutes=2))

    def test_browser_mode(self) -> None:
        from src.panel.browser import open_browser

        self.assertFalse(Plan.parse(PLAN).headless)
        self.assertTrue(Plan.parse(dict(PLAN, platform="linkedin")).headless)
        with self.assertRaises(ValueError):
            Plan.parse(dict(PLAN, headless="false"))
        with patch("src.live_cli._resolve_chrome_service"), patch("src.panel.browser.webdriver.Chrome") as chrome:
            for headless in (False, True):
                plan = Plan.parse(dict(PLAN, headless=headless))
                open_browser(headless=plan.headless)
                args = chrome.call_args.kwargs["options"].arguments
                self.assertEqual("--headless=new" in args, headless)
                self.assertTrue(any(a.startswith("--user-data-dir=") for a in args))

    def test_headless_and_block(self) -> None:
        opts = chromeBrowserOptions(headless=True).arguments
        self.assertIn("--headless=new", opts)
        self.assertNotIn("--start-maximized", opts)
        driver = MagicMock(current_url="https://hk.jobsdb.com/", title="Attention Required! | Cloudflare")
        driver.execute_script.return_value = "you have been blocked"
        with self.assertRaisesRegex(Pause, "Cloudflare"):
            inspect_page(driver, "jobsdb")

    def test_pause_stop_and_task_id(self) -> None:
        engine = Engine(MagicMock(side_effect=Pause("blocked")))
        engine.command("start", PLAN)
        engine.task.thread.join(2)
        self.assertEqual(engine.status()["state"], "paused")
        with self.assertRaises(ValueError):
            engine.command("start", PLAN)
        with self.assertRaises(ValueError):
            engine.command("resume", {"id": "stale"})
        engine.command("resume", engine.status())
        engine.task.thread.join(2)
        engine.command("stop", engine.status())
        self.assertEqual(engine.status()["state"], "stopped")
        self.assertEqual(engine.cycle.call_count, 2)

    def test_wait_interrupt(self) -> None:
        engine = Engine(lambda task: None)
        engine.command("start", PLAN)
        engine.command("stop", engine.status())
        engine.task.thread.join(2)
        self.assertEqual(engine.status()["state"], "stopped")

    def test_order_quota_and_duplicate(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(pipeline, "DEFAULT_HISTORY", Path(tmp) / "test.db"), \
                patch.object(pipeline, "Screen"), patch.object(pipeline.browser, "open_browser") as launch, \
                patch.object(pipeline.browser, "listing") as listing, \
                patch.object(pipeline.browser, "detail", side_effect=lambda d, t, p, card: card), \
                patch("src.panel.apply.send") as send:
            listing.side_effect = [[job("1")], [], [job("1"), job("2"), job("3")]]
            send.return_value = "SUCCESS"
            task = Task(Plan.parse(PLAN), pipeline.cycle, 1800)
            pipeline.cycle(task)
            launch.assert_called_once_with(headless=False)
            self.assertTrue(task.complete())
            self.assertEqual(task.keyword, "software engineering")
            self.assertEqual(task.counts["sent"], 2)
            self.assertEqual(send.call_count, 2)

    def test_preview_and_cancel(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(pipeline.browser, "detail", return_value=job("1")), \
                patch("src.panel.apply.send") as send:
            db = JobHistory(Path(tmp) / "test.db")
            task = Task(Plan.parse(dict(PLAN, submit=False)), pipeline.cycle, 60)
            pipeline.process(task, MagicMock(), db, MagicMock(), 1, job("1"), datetime.now(timezone.utc))
            send.assert_not_called()
            self.assertEqual(task.counts["matched"], 1)
            task = Task(Plan.parse(PLAN), pipeline.cycle, 60)
            screen = MagicMock()
            screen.accepts.side_effect = lambda j: task.stop()
            with self.assertRaises(Stopped):
                pipeline.process(task, MagicMock(), db, screen, 1, job("1"), datetime.now(timezone.utc))
            send.assert_not_called()

    def test_final_guard_before_reservation(self) -> None:
        from src.linkedin.review import submit
        from src.jobsdb.jobsdb_easy_applier import JobsDBEasyApplier

        stop = MagicMock(side_effect=Stopped())
        driver = MagicMock()
        button = MagicMock()
        db = MagicMock()
        card = job("1")
        card.link = "https://www.linkedin.com/jobs/view/1/"
        driver.current_url = card.link
        with patch("src.linkedin.review.scraper.sent_notice", return_value=False), self.assertRaises(Stopped):
            submit(driver, db, card, button, 50, stop)
        bot = MagicMock(allow_submit=True, history=db, driver=driver)
        bot._application_job_id = "1"
        driver.current_url = "https://hk.jobsdb.com/job/1/apply/review"
        with patch("src.jobsdb.jobsdb_easy_applier.attachments_visible", return_value=True), self.assertRaises(Stopped):
            JobsDBEasyApplier.submit_review(bot, button, stop)
        db.reserve.assert_not_called()
        button.click.assert_not_called()

    def test_does_not_retry_unknown(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(pipeline.browser, "detail") as detail:
            db = JobHistory(Path(tmp) / "test.db")
            db.save([job("1")], "browser-detail")
            self.assertTrue(db.reserve("jobsdb", "1", 50))
            task = Task(Plan.parse(PLAN), pipeline.cycle, 60)
            pipeline.process(task, MagicMock(), db, MagicMock(), 1, job("1"), datetime.now(timezone.utc))
            detail.assert_not_called()
            self.assertEqual(task.counts["sent"], 0)

    def test_api_guards(self) -> None:
        with Server(Engine(MagicMock(side_effect=Pause("blocked"))), 0) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                for extra, expected in [({}, 403), ({"X-Panel":"local","Origin":"https://example.org"}, 403),
                                        ({"X-Panel":"local","Host":"bad.test"}, 403), ({"X-Panel":"local"}, 200)]:
                    client = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                    client.request("POST", "/api/start", json.dumps(PLAN), {"Content-Type":"application/json", **extra})
                    response = client.getresponse()
                    response.read()
                    client.close()
                    self.assertEqual(response.status, expected)
            finally:
                server.shutdown()
