"""只用临时 SQLite 和预设模型回复，离线核对 CTgoodjobs 选岗。"""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.frontend import ct_selection as ct
from src.frontend.catalog import parse
from src.panel.models import Screen
from src.panel.screening import Decision
from src.preparation.history import JobHistory
from src.utils.job import Job


class CTSelectionTests(TestCase):
    def setUp(self) -> None:
        folder = self.enterContext(TemporaryDirectory())
        self.db = Path(folder) / "test.sqlite3"
        JobHistory(self.db)
        self.enterContext(patch.object(ct, "DEFAULT_HISTORY", self.db))
        self.choose = self.enterContext(patch.object(ct, "select_resume", return_value=("Agent", "智能体")))
        self.screen = Mock(spec=Screen)
        self.screen.evaluate.return_value = Decision(7, "经验相关", "engineering")
        self.card = dict(id="123", company="Example Ltd.", title="AI Engineer", posted="6d ago",
                         url="https://jobs.ctgoodjobs.hk/job/123/ai-engineer")
        self.detail = dict(self.card, posted="", company="Example Limited",
                           description="Develop AI agents.", apply_method="ctgoodjobs")

    def attempt(self, status: str, company: str = "Example Ltd.", job_id: str = "456") -> None:
        data = json.dumps(dict(title="AI engineer", company=company))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO jobs VALUES ('linkedin', ?, ?, '', '')", (job_id, data))
            db.execute("INSERT INTO attempts VALUES ('linkedin', ?, '', ?)", (job_id, status))

    def test_parsed_search_and_detail(self) -> None:
        listing, _ = parse("ctgoodjobs", "https://jobs.ctgoodjobs.hk/jobs/ai-engineer-jobs", """
            <article><a href="/job/123/ai-engineer">AI Engineer</a>
              <span class="company-name">Example Ltd.</span>
              <div class="jc-other"><div>3h ago</div></div></article>""")
        page, _ = parse("ctgoodjobs", self.card["url"], """
            <h1>AI Engineer</h1><div class="company-name">Example Limited</div>
            <div class="job-description">Develop AI agents.</div>
            <a class="act-apply" href="https://www.ctgoodjobs.hk/ctjob/apply/jobApply.asp?m_jobid=123">
              Apply Now</a>""")
        version, _ = ct.select(listing["jobs"][0], page["jobs"][0], self.screen)
        self.assertEqual(version, "Agent")
        job = self.screen.evaluate.call_args.args[0]
        self.assertEqual((job.platform, job.date_posted, job.get_platform_data("job_id")),
                         ("ctgoodjobs", "3h ago", "123"))

    def test_identity_and_time_gate(self) -> None:
        for changes in (dict(id="456"), dict(company=""), dict(title=""), dict(title="Data Engineer"),
                        dict(company="Other"), dict(url="https://jobs.ctgoodjobs.hk/job/789/ai"),
                        dict(apply_method="external"), dict(description=" "), dict(posted="8d ago")):
            with self.subTest(changes=changes):
                self.assertFalse(ct.select(self.card, dict(self.detail, **changes), self.screen)[0])
        for posted in ("7d ago", "168h ago", "", "unknown"):
            self.assertFalse(ct.select(dict(self.card, posted=posted), self.detail, self.screen)[0])
        self.screen.evaluate.assert_not_called()

    def test_timezone_and_date(self) -> None:
        now = datetime(2026, 12, 30, 9, tzinfo=ct.HK)
        for recent in ("6d ago", "167h ago", "5m ago", "2026-12-30", "2026-12-23T01:00:00Z"):
            self.assertTrue(ct._recent(recent, now))
        for invalid in ("2026-12-23T00:59:59Z", "2027-01-01", "2026-12-01"):
            self.assertFalse(ct._recent(invalid, now))

    def test_confirmed_or_unknown_attempts_are_skipped(self) -> None:
        self.attempt("SUCCESS", company="Different", job_id="123")
        self.assertFalse(ct.duplicate_reason(self.detail))
        self.attempt("UNKNOWN")
        self.assertIn("UNKNOWN", ct.select(self.card, self.detail, self.screen)[1])
        self.screen.evaluate.assert_not_called()
        self.assertIn("SUCCESS", ct.duplicate_reason(dict(self.detail, company="Different")))

    def test_linkedin_can_reserve_during_evaluation(self) -> None:
        def evaluate(job: Job) -> Decision:
            self.attempt("UNKNOWN")
            return Decision(8, "相关", "engineering")

        self.screen.evaluate.side_effect = evaluate
        self.assertEqual(ct.select(self.card, self.detail, self.screen)[0], "")

    def test_model_and_pdf_selection(self) -> None:
        self.screen.evaluate.return_value = Decision(None, "待确认", "review", action="review")
        self.assertEqual(ct.select(self.card, self.detail, self.screen), ("", "待确认"))
        self.choose.assert_not_called()
        self.screen.evaluate.return_value = Decision(None, "可尝试", "engineering", action="stretch")
        for code in ("Software", "AI", "Chinese"):
            self.choose.return_value = (code, "简历")
            self.assertEqual(ct.select(self.card, self.detail, self.screen)[0],
                             "" if code == "Chinese" else code)
