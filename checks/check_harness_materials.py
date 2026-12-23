"""合成资料离线跑通材料选择、上游调用契约、真实 PDF 测量和交付边界。"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import wrap
import unittest
from unittest.mock import Mock, patch

from reportlab.lib.pagesizes import letter
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

from src.harness.layout import inspect_pdf
from src.harness.matcher import Matcher
from src.harness.prepare import create_draft, fit_cv, job_identity, print_settings, render
from src.harness.router import Router
from src.harness.screen import Fact, Profile, Verdict
from src.harness.writer import Selection, adapt, choose
from src.jobsdb.text_application import job_documents
from src.utils.job import Job


def sample_pdf(path: Path, pages: int, text: str, margin: int = 15, *, short: bool = False) -> None:
    """均匀排放合成文字，让 PDFium 直接量到指定留白，不伪造测量结果。"""
    pdf = Canvas(str(path), pagesize=letter)
    height = letter[1] / mm
    lines = wrap(text, width=72)
    while len(lines) < 24:
        lines.append("Sample text for measuring the physical bounds of the printed page.")
    start = margin + 4
    end = height - margin - (70 if short else 2)
    step = (end - start) / (len(lines) - 1)
    for _ in range(pages):
        pdf.setFont("Helvetica", 10)
        for index, line in enumerate(lines):
            pdf.drawString(30 * mm, (height - start - index * step) * mm, line)
        if short:
            # 短页脚不能使正文不足的页面误判合格。
            pdf.drawString(100 * mm, 6 * mm, "1")
        pdf.showPage()
    pdf.save()


class HarnessMaterialsTests(unittest.TestCase):
    def setUp(self) -> None:
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.job = Job("Data Engineer", "Demo Systems", "Hong Kong", "", "Easy Apply",
                       description="Maintain Python data imports and validate SQL reports.")
        self.profile = Profile(
            prefer=["Engineering"], avoid=[],
            facts={
                "imports": Fact(heading="Python imports", detail="Built Python import tools.",
                                short="Python tools", letter="I built Python import tools."),
                "reports": Fact(heading="SQL reports", detail="Validated SQL reports.",
                                short="SQL checks", letter="I validated SQL reports."),
            },
        )
        self.master = {
            "summary": "Data engineer.", "personalInfo": {"name": "Demo Applicant"},
            "workExperience": [{"description": ["Built Python import tools.", "Validated SQL reports."],
                                "descriptionStyles": ["plain", "bullet"]}],
            "additional": {"technicalSkills": ["Go", "SQL", "Python"]},
        }
        self.plan = Selection(focus=["reports", "imports"], keywords=["SQL", "Python"])
        self.requirements = dict(required_skills=["SQL"], preferred_skills=["Python"], keywords=["SQL", "Python"])
        self.report = {
            "saved": True, "resume_id": "copy", "job_id": "post",
            "resume": {"resume_id": "copy", "parent_id": "source", "is_master": False},
            "validation": {"valid": True, "violations": [], "grounding_warnings": []},
        }
        # 实际执行 Matcher.tailor，替换所有进程和网络边界。
        with patch.object(Matcher, "__init__", return_value=None):
            self.matcher = Matcher()
        self.matcher.call = Mock(side_effect=self.respond)
        self.matcher.pdf = Mock(side_effect=self.print_fixture)
        self.body = ""
        self.stored = adapt(self.master, self.profile, self.plan)

    def respond(self, tool: str, **fields: object) -> dict:
        if tool == "add_job":
            return {"job_id": "post"}
        if tool == "tailor_and_verify":
            return self.report
        if tool == "get_resume":
            return dict(self.report["resume"], resume_data=self.stored)
        if tool == "verify_resume":
            return {"issues": [], "page_count": 2}
        if tool == "check_facts":
            return {}
        if tool == "set_cover_letter":
            self.assertEqual(fields["resume_id"], "copy")
            self.body = str(fields["content"])
            return {}
        self.fail(f"测试不允许的上游操作 {tool}")

    def print_fixture(self, resume_id: str, path: Path, settings: dict, *, letter: bool = False) -> None:
        self.assertEqual(resume_id, "copy")
        if letter:
            sample_pdf(path, 1, self.body, margin=25, short=settings["horizontal"] == 10)
        else:
            sample_pdf(path, 2, "Built Python import tools. Validated SQL reports.")

    def render_draft(self, letter: str) -> dict:
        return render(self.matcher, self.job, self.profile, "source", self.master,
                      self.plan, self.report, self.root, letter)

    def test_draft_preserves_master_and_does_not_track_application(self) -> None:
        original = deepcopy(self.master)
        result = create_draft(self.matcher, self.job, "source", self.master, self.profile,
                              self.plan, self.root, self.requirements)
        self.assertEqual(self.master, original)
        self.assertEqual(result["resume_id"], "copy")
        posted, tailored = self.matcher.call.call_args_list
        self.assertEqual(posted.args, ("add_job",))
        self.assertEqual(posted.kwargs["keywords"], self.requirements)
        self.assertEqual(posted.kwargs["job_description"], self.job.description)
        self.assertEqual(tailored.args, ("tailor_and_verify",))
        self.assertIs(tailored.kwargs["track_application"], False)
        self.assertEqual(tailored.kwargs["source_resume_id"], "source")
        self.assertEqual(tailored.kwargs["job_id"], "post")
        self.assertEqual(tailored.kwargs["max_pages"], 2)
        data = tailored.kwargs["resume_data"]
        self.assertEqual(data["workExperience"][0]["description"], ["Validated SQL reports.", "Built Python import tools."])
        self.assertEqual(data["workExperience"][0]["descriptionStyles"], ["bullet", "plain"])
        self.assertEqual(data["additional"]["technicalSkills"], ["SQL", "Python", "Go"])
        self.assertEqual(data["personalInfo"], original["personalInfo"])

    def test_wrong_source_or_tracker_stops_before_printing(self) -> None:
        for bad in ({"is_master": True}, {"application_id": "unexpected"}, {"parent_id": "other"}):
            with self.subTest(bad=bad), patch.dict(self.report["resume"], bad):
                with self.assertRaises(ValueError):
                    self.render_draft("required")
        self.matcher.call.assert_not_called()
        self.matcher.pdf.assert_not_called()
        self.assertFalse((self.root / "manifest.json").exists())

    def test_upstream_rejection_leaves_pending_marker(self) -> None:
        self.report["resume"]["application_id"] = "unexpected"
        with self.assertRaises(RuntimeError):
            create_draft(self.matcher, self.job, "source", self.master, self.profile, self.plan, self.root, self.requirements)
        state = json.loads((self.root / "matcher.json").read_text(encoding="utf-8"))
        self.assertEqual(state, {"master": "source", "pending": "tailor", "job_id": "post"})
        self.assertEqual(self.matcher.call.call_count, 2)
        self.assertFalse((self.root / "manifest.json").exists())

    def test_changed_copy_cannot_be_exported(self) -> None:
        self.stored["summary"] = "A fabricated claim."
        with self.assertRaises(ValueError):
            self.render_draft("required")
        self.matcher.pdf.assert_not_called()

    def test_selection_retries_bad_id_and_missing_keyword(self) -> None:
        router = Mock(spec=Router)
        router.ask.side_effect = [
            {"focus": ["unknown", "imports"], "keywords": ["SQL", "Python"]},
            {"focus": ["reports", "imports"], "keywords": ["SQL", "Rust"]},
            self.plan.model_dump(),
        ]
        result = choose(self.job, self.profile, Verdict("strong", "match", ("reports",)), router)
        self.assertEqual(result, self.plan)
        self.assertEqual(router.ask.call_count, 3)
        self.master["workExperience"][0]["description"].append("Validated SQL reports.")
        with self.assertRaises(ValueError):
            create_draft(self.matcher, self.job, "source", self.master, self.profile, result, self.root, self.requirements)
        self.matcher.call.assert_not_called()

    def test_unknown_skips_letter_and_verifies_cv(self) -> None:
        result = self.render_draft("unknown")
        self.assertEqual(result["letter"], "unknown")
        self.assertNotIn("cover", result)
        self.assertFalse(result["submitted"])
        self.assertEqual(result["status"], "draft")
        self.assertEqual(json.loads((self.root / "manifest.json").read_text(encoding="utf-8")), result)
        self.assertTrue((self.root / "CV.pdf").is_file())
        self.assertFalse((self.root / "Cover-Letter.pdf").exists())
        self.assertEqual([c.args[0] for c in self.matcher.call.call_args_list], ["get_resume", "verify_resume"])
        self.matcher.call.assert_called_with("verify_resume", resume_id="copy", job_id="post",
                                             print_settings=print_settings(), max_pages=2)

    def test_jobsdb_text_binds_both_files_to_verified_original(self) -> None:
        self.job.platform = "jobsdb"
        self.job.platform_specific_data["job_id"] = "123"
        self.job.company = "Demo Systems 香港"
        self.job.description += "\nAdditional preference for Rust."
        self.plan.keywords.append("Rust")
        screening = dict(action="strong", evidence=["reports"],
                         audit=dict(preference="wanted", eligibility="clear", barrier=None))
        (self.root / "screen.json").write_text(json.dumps(screening), encoding="utf-8")
        result = self.render_draft("text")
        body = (self.root / "Cover-Letter.txt").read_bytes().decode("utf-8")
        with patch("src.jobsdb.text_application.destination", return_value=self.root):
            self.assertEqual(job_documents(self.job), (self.root / "CV.pdf", body))
        self.assertEqual(body.count(self.job.title), 1)
        self.assertEqual(body.count(self.job.company), 1)
        self.assertIn("SQL and Python", body)
        self.assertNotIn("Rust", body)
        self.assertTrue(body.endswith("Demo Applicant"))
        self.assertFalse((self.root / "Cover-Letter.pdf").exists())
        self.assertEqual([c.args[0] for c in self.matcher.call.call_args_list],
                         ["get_resume", "verify_resume", "check_facts"])
        self.matcher.pdf.assert_called_once()
        self.assertEqual(result["letter"], "text")
        self.assertFalse(result["submitted"])
        self.assertEqual(result["platform"], "jobsdb")
        self.assertEqual(result["job_id"], "123")
        self.assertEqual(result["description_sha256"], sha256(self.job.description.encode("utf-8")).hexdigest())
        self.assertEqual(set(result["files"]), {"CV.pdf", "Cover-Letter.txt"})
        for filename, checksum in result["files"].items():
            self.assertEqual(checksum, sha256((self.root / filename).read_bytes()).hexdigest())
        self.assertEqual(json.loads((self.root / "manifest.json").read_text(encoding="utf-8")), result)
        self.job.description += " Changed."
        self.assertNotEqual(result["description_sha256"], job_identity(self.job)["description_sha256"])

    def test_text_requires_jobsdb_and_fact_checks_before_writing(self) -> None:
        self.job.platform_specific_data["job_id"] = "123"
        with self.assertRaises(ValueError):
            self.render_draft("text")
        self.matcher.call.assert_not_called()
        self.job.platform = "jobsdb"
        self.matcher.call.side_effect = [
            dict(self.report["resume"], resume_data=self.stored),
            {"page_count": 2, "issues": []}, {"reports": ["added_number"]},
        ]
        with self.assertRaises(ValueError):
            self.render_draft("text")
        self.assertTrue((self.root / "letter-warnings.json").is_file())
        self.assertFalse((self.root / "Cover-Letter.txt").exists())
        self.assertFalse((self.root / "manifest.json").exists())

    def test_required_letter_reflows_without_changing_facts(self) -> None:
        result = self.render_draft("required")
        self.assertTrue(result["cover"]["passed"])
        self.assertEqual(result["cover"]["settings"]["horizontal"], 14)
        self.assertIn("Demo Systems", self.body)
        self.assertLess(self.body.index("I validated"), self.body.index("I built"))
        self.assertEqual((self.root / "Cover-Letter.pdf").read_bytes(), (self.root / "letter-2.pdf").read_bytes())
        checks = [c.kwargs["rows"] for c in self.matcher.call.call_args_list if c.args[0] == "check_facts"]
        self.assertEqual(len(checks), 2)
        self.assertEqual(checks[0], checks[1])
        self.assertEqual(checks[0][0]["before"], self.profile.facts["reports"].detail)

    def test_letter_fact_warning_prevents_delivery(self) -> None:
        self.matcher.call.side_effect = [
            dict(self.report["resume"], resume_data=self.stored),
            {"page_count": 2, "issues": []}, {"reports": ["added_number"]},
        ]
        with self.assertRaises(ValueError):
            self.render_draft("required")
        self.assertTrue((self.root / "letter-warnings.json").is_file())
        self.assertFalse((self.root / "Cover-Letter.pdf").exists())
        self.assertFalse((self.root / "manifest.json").exists())

    def test_cv_retries_overflow_then_exports_verified_bytes(self) -> None:
        def print_cv(resume_id: str, path: Path, settings: dict) -> None:
            pages = 3 if settings["itemSpacing"] == 3 else 2
            sample_pdf(path, pages, "Built Python import tools. Validated SQL reports.")

        self.matcher.pdf.side_effect = print_cv
        result = fit_cv(self.matcher, self.report, self.profile, self.root)
        self.assertTrue(result["passed"])
        self.assertEqual(result["settings"]["itemSpacing"], 2)
        self.assertEqual(self.matcher.pdf.call_count, 2)
        self.assertEqual((self.root / "CV.pdf").read_bytes(), (self.root / "cv-2.pdf").read_bytes())
        self.assertTrue((self.root / "cv-1-3.png").exists())

    def test_short_pages_even_with_footer_never_pass(self) -> None:
        def short_cv(resume_id: str, path: Path, settings: dict) -> None:
            sample_pdf(path, 2, "Built Python import tools. Validated SQL reports.", short=True)

        self.matcher.pdf.side_effect = short_cv
        with self.assertRaises(ValueError):
            self.render_draft("unknown")
        self.assertEqual([c.args[2]["itemSpacing"] for c in self.matcher.pdf.call_args_list], [3, 4, 5])
        check = inspect_pdf(self.root / "cv-3.pdf", 2, 15, previews=False)
        self.assertIn("2:underfilled", check["issues"])
        self.assertFalse((self.root / "CV.pdf").exists())
        self.assertFalse((self.root / "manifest.json").exists())

    def test_upstream_recheck_can_reject_a_full_pdf(self) -> None:
        self.matcher.call.side_effect = [
            dict(self.report["resume"], resume_data=self.stored),
            {"page_count": 2, "issues": ["garbled_glyphs"]},
        ]
        with self.assertRaises(ValueError):
            self.render_draft("none")
        self.assertFalse((self.root / "CV.pdf").exists())
        self.assertFalse((self.root / "manifest.json").exists())

    def test_missing_text_stops_before_spacing_retry(self) -> None:
        def incomplete(resume_id: str, path: Path, settings: dict) -> None:
            sample_pdf(path, 2, "Built Python import tools.")

        self.matcher.pdf.side_effect = incomplete
        with self.assertRaises(ValueError):
            self.render_draft("unknown")
        self.matcher.pdf.assert_called_once()
        self.assertFalse((self.root / "CV.pdf").exists())
        self.assertFalse((self.root / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
