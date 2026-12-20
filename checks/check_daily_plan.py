import json
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import httpx
from click.testing import CliRunner

from src.daily_plan import plan
from src.live_cli import main
from src.preparation.history import JobHistory, legacy_job
from src.utils.job import Job
from src.utils.llm_providers import create_llm


class DailyPlanTests(unittest.TestCase):
    def test_platform_limit_and_shared_limit(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.db"
            db = JobHistory(path, platform_limits={"jobsdb": 1, "linkedin": 2})
            jobs = [legacy_job({"job_id": str(i), "title": "Engineer", "apply_button_type": "Quick Apply"})
                    for i in (1, 2)]
            jobs += [Job("Engineer", "Test", "HK", f"https://www.linkedin.com/jobs/view/{i}/",
                         "Easy Apply", platform_specific_data={"job_id": str(i)}) for i in (1, 2)]
            db.save(jobs, "browser-detail")
            self.assertTrue(db.reserve("jobsdb", "1", 2))
            self.assertFalse(db.reserve("jobsdb", "2", 2))
            self.assertEqual(db.remaining("jobsdb", 2), 0)
            self.assertEqual(db.remaining("linkedin", 2), 1)
            self.assertTrue(db.reserve("linkedin", "1", 2))
            self.assertFalse(db.reserve("linkedin", "2", 2))
            db.resolve("jobsdb", "1", sent=False)
            self.assertTrue(db.reserve("jobsdb", "2", 2))
            db.resolve("jobsdb", "2", sent=True)
            self.assertEqual(db.remaining("jobsdb", 50), 0)
            self.assertEqual(db.remaining("linkedin", 50), 1)
            with patch("src.live_cli.init_browser") as browser:
                result = CliRunner().invoke(main, ["--platform", "jobsdb", "--history", str(path),
                                                  "--platform-limit", "1", "--submit"])
                self.assertEqual(result.exit_code, 0, result.output)
                browser.assert_not_called()

    def test_flash_request_offline(self) -> None:
        def mock_endpoint(request: httpx.Request) -> httpx.Response:
            self.assertEqual(str(request.url), "https://api.deepseek.com/chat/completions")
            body = json.loads(request.content)
            self.assertEqual(body["model"], "deepseek-flash")
            self.assertEqual(body["thinking"], {"type": "disabled"})
            return httpx.Response(200, json={
                "id": "mock", "object": "chat.completion", "created": 1, "model": body["model"],
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "8"},
                             "finish_reason": "stop"}]})
        with httpx.Client(transport=httpx.MockTransport(mock_endpoint)) as client:
            llm = create_llm("deepseek", api_key="fake", http_client=client, max_retries=0)
            self.assertEqual(llm.invoke("Test").content, "8")
        custom = create_llm("deepseek", api_key="fake", model="deepseek-v4-pro")
        self.assertIsNone(custom.extra_body)

    def test_preflight_and_probe(self) -> None:
        runner = CliRunner()
        with runner.isolated_filesystem(), patch.dict("os.environ", {}, clear=True), \
                patch("src.live_cli.init_browser") as browser, patch("src.utils.llm_providers.create_llm") as llm:
            preview = runner.invoke(plan, ["--provider", "deepseek"])
            self.assertEqual(preview.exit_code, 0, preview.output)
            for text in ("0/30", "0/20", "deepseek-flash", "DEEPSEEK_API_KEY"):
                self.assertIn(text, preview.output)
            self.assertFalse(Path("data_folder").exists())
            args = ["--platform", "jobsdb", "--provider", "deepseek", "--check-model"]
            self.assertNotEqual(runner.invoke(main, args).exit_code, 0)
            self.assertNotEqual(runner.invoke(main, args + ["--submit"]).exit_code, 0)
            self.assertNotEqual(runner.invoke(main, ["--platform", "linkedin", "--max-jobs", "20"]).exit_code, 0)
            llm.assert_not_called()
            with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "private-placeholder"}):
                llm.return_value.invoke.return_value = Mock(content="8")
                checked = runner.invoke(main, args)
                self.assertEqual(checked.exit_code, 0, checked.output)
                self.assertNotIn("private-placeholder", checked.output)
                self.assertEqual(llm.call_args.kwargs["model"], "deepseek-flash")
                llm.return_value.invoke.assert_called_once()
            browser.assert_not_called()

    def test_recent_and_distinct_company_shortlist(self) -> None:
        from src.preparation.matching import Fact, daily_ranking
        profile = {"skills": ["Python", "SQL"], "one_per_company": True, "priority_companies": ["Beta"],
                   "engineering_screen": True, "verify_specialties": ["Azure"]}
        facts = [Fact("work", "Used Python and SQL", "local")]
        with tempfile.TemporaryDirectory() as root:
            history = JobHistory(Path(root) / "test.db")
            for i, company in enumerate(("Stale", "Alpha", "Beta", "Beta", "Too senior", "No evidence")):
                description = "Design Python services with SQL and test code."
                if i == 4:
                    description += " 4-5 years of experience."
                if i == 5:
                    description += " Solid experience with Azure."
                job = legacy_job({"job_id": str(i), "title": "Developer", "company": company,
                                  "description": description, "apply_button_type": "Quick Apply"})
                history.save([job], "browser-detail", "2026-03-01" if i == 0 else "2026-12-15")
            recent = history.jobs(since=date(2026, 12, 7))
            self.assertEqual(len(recent), 5)
            _, pool, top = daily_ranking(recent, profile, facts, date(2026, 12, 20), 50, 5)
            self.assertEqual(len(pool), 3)
            self.assertEqual([job.company for job, _, _ in top], ["Beta", "Alpha"])
