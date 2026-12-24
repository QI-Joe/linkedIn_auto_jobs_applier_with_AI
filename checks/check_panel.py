"""不连接招聘网站，不需要模型密钥，不发送申请。"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from selenium.common.exceptions import WebDriverException

from src.harness.screen import Verdict
from src.panel import pipeline
from src.panel.browser import Listing, inspect_page, last_page
from src.panel.config import Plan
from src.panel.screening import Decision
from src.panel.runner import Engine, Pause, Stopped, Task
from src.panel.search import address, expiry
from src.panel.server import Server
from src.preparation.history import JobHistory
from src.utils.job import Job
from src.utils.utils import chromeBrowserOptions

PLAN = dict(platform="jobsdb", keywords=["AI engineering", "software engineering"], hours=336,
            target=2, submit=False)
FULL_PLAN = dict(PLAN, model="harness", draft=True, submit=True)


def job(key: str) -> Job:
    return Job("AI Engineer", "Demo", "Hong Kong", "https://hk.jobsdb.com/job/" + key,
               "Quick Apply", "jobsdb", description="Python for LLM services and AI infrastructure.",
               date_posted="2d ago", platform_specific_data={"job_id": key})


def passing_screen() -> MagicMock:
    screen = MagicMock()
    screen.evaluate.return_value = Decision(9, "技能匹配", "engineering", verdict=Verdict("strong", "合成记录"))
    return screen


class PanelTests(unittest.TestCase):
    def test_filters(self) -> None:
        self.assertEqual(address(Plan.parse(PLAN), PLAN["keywords"][0], 2),
                         "https://hk.jobsdb.com/ai-engineering-jobs?daterange=14&page=2")
        li = Plan.parse(dict(PLAN, platform="linkedin", hours=1))
        keyword = '("AI Engineer" OR "ML Engineer") AND Python NOT Manager'
        query = parse_qs(urlsplit(address(li, keyword, 2)).query)
        self.assertEqual(query["keywords"], [keyword])
        self.assertEqual(query["f_TPR"], ["r86400"])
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

        self.assertTrue(Plan.parse(PLAN).headless)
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

    def test_stop_while_running(self) -> None:
        started = Event()

        def busy(task: Task) -> None:
            started.set()
            task.cancel.wait(2)

        engine = Engine(busy)
        engine.command("start", PLAN)
        self.assertTrue(started.wait(2))
        engine.command("stop", engine.status())
        engine.task.thread.join(2)
        self.assertEqual(engine.status()["state"], "stopped")

    def test_order_quota_and_duplicate(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(pipeline, "DEFAULT_HISTORY", Path(tmp) / "test.db"), \
                patch.object(pipeline, "Screen", return_value=passing_screen()), patch.object(pipeline.browser, "open_browser") as launch, \
                patch.object(pipeline.browser, "listing") as listing, \
                patch.object(pipeline.browser, "detail", side_effect=lambda d, t, p, card: card), \
                patch("src.panel.pipeline.select_resume", return_value=("AI", "sample")), \
                patch("src.harness.application.ensure_materials", return_value="created") as prepare, \
                patch("src.panel.apply.send") as send:
            listing.side_effect = [Listing([job("1")]), Listing([]), Listing([job("1"), job("2"), job("3")])]
            send.return_value = "SUCCESS"
            task = Task(Plan.parse(FULL_PLAN), pipeline.cycle)
            pipeline.cycle(task)
            self.assertEqual(prepare.call_count, 2)
            launch.assert_called_once_with(headless=True)
            self.assertTrue(task.complete())
            self.assertEqual(task.keyword, "software engineering")
            self.assertEqual(task.counts["sent"], 2)
            self.assertEqual(send.call_count, 2)

    def test_preview_and_cancel(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(pipeline.browser, "detail", return_value=job("1")), \
                patch("src.panel.apply.send") as send:
            db = JobHistory(Path(tmp) / "test.db")
            task = Task(Plan.parse(dict(PLAN, submit=False)), pipeline.cycle)
            pipeline.process(task, MagicMock(), db, passing_screen(), 1, job("1"), datetime.now(timezone.utc))
            send.assert_not_called()
            self.assertEqual(task.counts["matched"], 1)
            task = Task(Plan.parse(PLAN), pipeline.cycle)
            screen = MagicMock()
            screen.evaluate.side_effect = lambda j: task.stop() or Decision(9, "技能匹配", "engineering")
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
            task = Task(Plan.parse(FULL_PLAN), pipeline.cycle)
            pipeline.process(task, MagicMock(), db, passing_screen(), 1, job("1"), datetime.now(timezone.utc))
            detail.assert_not_called()
            self.assertEqual(task.counts["sent"], 0)

    def run_pages(self, plan: dict, pages: list[Listing], outcomes: list[str]) -> dict:
        with TemporaryDirectory() as tmp, patch.object(pipeline, "DEFAULT_HISTORY", Path(tmp) / "test.db"), \
                patch.object(pipeline, "Screen", return_value=passing_screen()), patch.object(pipeline.browser, "open_browser") as launch, \
                patch.object(pipeline.browser, "listing", side_effect=pages) as listing, \
                patch.object(pipeline.browser, "inspect_page"), \
                patch.object(pipeline.browser, "detail", side_effect=lambda d, t, p, card: card), \
                patch("src.panel.pipeline.select_resume", return_value=("AI", "sample")), \
                patch("src.harness.application.ensure_materials", return_value="reused"), \
                patch("src.panel.apply.send", side_effect=outcomes) as send:
            engine = Engine(pipeline.cycle)
            engine.command("start", plan)
            engine.task.thread.join(4)
            state = engine.status()
            self.assertFalse(engine.task.thread.is_alive())
            self.assertEqual(state["state"], "done", state["events"][0])
            launch.assert_called_once()
            launch.return_value.__exit__.assert_called_once()
            self.assertEqual(listing.call_count, len(pages))
            self.assertEqual(send.call_count, len(outcomes))
            return state

    def test_exhausted_under_target_both_sites(self) -> None:
        for site in ("jobsdb", "linkedin"):
            with self.subTest(site=site):
                cards = [job(str(i)) for i in range(18)]
                for i, card in enumerate(cards):
                    card.date_posted = "8 minutes ago"
                    if site == "linkedin":
                        card.platform = site
                        card.link = f"https://www.linkedin.com/jobs/view/{i}/"
                        card.apply_method = "Easy Apply"
                    if i < 10:
                        card.apply_method = "External"
                    elif i < 15:
                        card.apply_method = "Applied"
                # 首词全不可投，第二词首页重复，后面还有三个新岗位。
                pages = [Listing(cards[:15]), Listing(cards[:15]), Listing(cards[:8]),
                         Listing(cards[14:], last=True)]
                base = FULL_PLAN if site == "jobsdb" else dict(PLAN, submit=True)
                plan = dict(base, platform=site, hours=1 if site == "linkedin" else 336, target=20)
                result = self.run_pages(plan, pages, ["SUCCESS", "QUESTIONS", "SUCCESS"])
                self.assertEqual(result["finish_reason"], "exhausted")
                self.assertEqual((result["found"], result["scanned"]), (18, 18))
                self.assertEqual((result["sent"], result["skipped"], result["review"]), (2, 16, 1))
                self.assertIn("成功投递 2 份，跳过 16 个", result["events"][0]["text"])

    def test_more_than_five_pages_and_preview(self) -> None:
        pages = [Listing([job(str(n))]) for n in range(7)] + [Listing([])]
        state = self.run_pages(dict(PLAN, keywords=["one"], target=20, submit=False), pages, [])
        self.assertEqual((state["matched"], state["sent"], state["skipped"]), (7, 0, 0))
        self.assertEqual(state["finish_reason"], "exhausted")

    def test_empty_or_all_skipped(self) -> None:
        empty = self.run_pages(PLAN, [Listing([]), Listing([])], [])
        self.assertEqual((empty["found"], empty["skipped"], empty["sent"]), (0, 0, 0))
        old = job("12")
        old.apply_method = "Applied"
        expired = job("13")
        expired.date_posted = "20 days ago"
        state = self.run_pages(PLAN, [Listing([old], True), Listing([old, expired], True)], [])
        self.assertEqual((state["finish_reason"], state["skipped"]), ("exhausted", 2))

    def test_target_does_not_skip_unvisited_cards(self) -> None:
        state = self.run_pages(dict(FULL_PLAN, target=1), [Listing([job("1"), job("2")])], ["SUCCESS"])
        self.assertEqual((state["finish_reason"], state["scanned"], state["found"]), ("target", 1, 2))
        self.assertEqual(state["skipped"], 0)

    def test_pagination_markers(self) -> None:
        self.assertFalse(last_page('<a rel="next" href="?page=2">Next</a>'))
        self.assertTrue(last_page('<nav><a>1</a><span aria-current="page">2</span></nav>'))
        self.assertTrue(last_page('<button aria-label="Next page" aria-disabled="true">→</button>'))
        self.assertFalse(last_page('<div>Unrecognized layout</div>'))

    def test_quota_finishes_without_opening_browser(self) -> None:
        with patch.object(pipeline, "JobHistory") as db, patch.object(pipeline.browser, "open_browser") as launch:
            db.return_value.remaining.return_value = 0
            task = Task(Plan.parse(FULL_PLAN), pipeline.cycle)
            task.run()
            self.assertEqual((task.state, task.finish_reason), ("done", "quota"))
            launch.assert_not_called()

    def test_list_waits_for_stable_cards(self) -> None:
        task = Task(Plan.parse(PLAN), pipeline.cycle)
        task.keyword = "AI engineering"
        driver = MagicMock(page_source='<nav><button disabled aria-label="Next">Next</button></nav>')
        pages = [[job("1")], [job("1"), job("2")], [job("1"), job("2")]]
        with patch.object(pipeline.browser, "inspect_page", return_value="jobs"), \
                patch.object(pipeline.browser, "parse_listing", side_effect=pages):
            page = pipeline.browser.listing(driver, task, 1)
        self.assertTrue(page.last)
        self.assertEqual(len(page.cards), 2)
        driver.get.assert_called_once()

    def test_wait_for_original_button_without_click(self) -> None:
        from src.utils.ui_ready import action_ready
        button = MagicMock(text="Continue")
        button.is_enabled.side_effect = [False, True]
        self.assertTrue(action_ready(MagicMock(), button, "Continue"))
        button.text = "Submit application"
        self.assertFalse(action_ready(MagicMock(), button, "Continue"))
        button.click.assert_not_called()

    def test_preview_is_opt_in_private_and_task_scoped(self) -> None:
        engine = Engine(MagicMock())
        task = Task(Plan.parse(PLAN), engine.cycle)
        engine.task = task
        driver = MagicMock()
        driver.current_url = "https://hk.jobsdb.com/job/123/apply"
        driver.find_elements.return_value = []
        driver.execute_cdp_cmd.return_value = {"data": "private-frame"}
        view = dict(id=task.id, view=True)
        capture = task.preview.capture
        capture(driver, "off")
        driver.execute_cdp_cmd.assert_not_called()
        self.assertEqual(engine.preview(view), {})
        capture(driver, "on")
        self.assertEqual(engine.preview(view)["image"], "private-frame")
        self.assertNotIn("private-frame", str(engine.status()))
        self.assertEqual(engine.preview(dict(view, id="old")), {})
        engine.preview(dict(view, view=False))
        self.assertEqual(engine.preview(view), {})
        driver.current_url = "https://hk.jobsdb.com/login"
        capture(driver, "login")
        driver.current_url = "https://other.example/job/123"
        capture(driver, "off-site")
        self.assertEqual(engine.preview(view), {})
        driver.current_url = "https://hk.jobsdb.com/job/123"
        driver.find_elements.return_value = [MagicMock()]
        capture(driver, "password")
        driver.execute_cdp_cmd.assert_called_once()
        driver.find_elements.return_value = []
        capture(driver, "new")
        task.stop()
        self.assertEqual(task.preview.frame, {})
        self.assertEqual(engine.preview(view), {})

    def test_preview_failure_drops_previous_frame(self) -> None:
        task = Task(Plan.parse(PLAN), MagicMock())
        driver = MagicMock(current_url="https://hk.jobsdb.com/job/123/apply")
        driver.find_elements.return_value = []
        driver.execute_cdp_cmd.side_effect = [{"data": "private"}, WebDriverException("offline")]
        task.preview.poll()
        task.preview.capture(driver, "材料")
        self.assertEqual(task.preview.poll()["image"], "private")
        task.preview.capture(driver, "审阅")
        self.assertEqual(task.preview.poll(), {})

    def test_preview_requires_this_job_and_this_approval(self) -> None:
        engine = Engine(MagicMock())
        task = engine.task = Task(Plan.parse(dict(PLAN, platform="linkedin", hours=1)), engine.cycle)
        driver = MagicMock(current_url="https://www.linkedin.com/jobs/view/123/")
        driver.find_elements.return_value = []
        driver.execute_cdp_cmd.return_value = {"data": "private"}
        previous = dict(id=task.id, view=True)

        def review() -> None:
            nonlocal previous
            approval = engine.status()["approval"]
            view = dict(id=task.id, view=True, job_id=approval["job_id"], token=approval["token"])
            self.assertEqual(engine.preview(view), {})
            task.preview.capture(driver, "审阅")
            self.assertEqual(engine.preview(previous), {})
            self.assertEqual(engine.preview(dict(view, job_id="456")), {})
            frame = engine.preview(view)
            self.assertEqual((frame["job_id"], frame["token"]), ("123", view["token"]))
            driver.current_url = "https://www.linkedin.com/jobs/view/456/"
            task.preview.capture(driver, "错误页面")
            self.assertEqual(engine.preview(view), {})
            driver.current_url = "https://www.linkedin.com/jobs/view/123/"
            previous = view
            engine.command("decide", dict(view, approve=False))

        # 即使是同一岗位，重试审批也不得复用上次截图。
        for _ in range(2):
            self.assertFalse(task.confirm_submission(job("123"), "AI", review))
            self.assertEqual(engine.preview(previous), {})

    def test_api_guards(self) -> None:
        with Server(Engine(MagicMock(side_effect=Pause("blocked"))), 0) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                for origin, expected in [("", 403), ("https://other.example", 403),
                                         (f"http://127.0.0.1:{server.server_port}", 200)]:
                    client = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
                    client.request("POST", "/api/preview", "{}", {"X-Panel": "local",
                                   "Origin": origin, "Content-Type": "application/json"})
                    response = client.getresponse()
                    response.read()
                    client.close()
                    self.assertEqual(response.status, expected)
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
