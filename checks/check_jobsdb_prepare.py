"""用合成经历和 PDF 验证 JobsDB 材料从首次生成到再次使用的完整链路。"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from checks.check_harness_materials import sample_pdf
from src.harness import workflow
from src.harness.prepare import save
from src.harness.screen import Fact, Profile, evaluate
from src.jobsdb.text_application import DocumentCheck
from src.utils.job import Job


def fake_matcher(profile: Profile) -> Mock:
    """只替换 Matcher 的外部调用。资料由调用方提供，保留实际排版及文件检查。"""
    lines = [fact.detail for fact in profile.facts.values()]
    master = dict(summary="Engineer.", personalInfo={"name": "Test Applicant"},
                  workExperience=[dict(description=lines)], additional=dict(technicalSkills=["Python", "SQL"]))
    draft = dict(resume_id="copy", parent_id="master", is_master=False)
    state = {}

    def tailor(master_id: str, job_id: str, data: dict, settings: dict) -> dict:
        state["data"] = data
        return dict(saved=True, resume=draft, resume_id="copy", job_id=job_id,
                    validation=dict(valid=True, violations=[], grounding_warnings=[]))

    def respond(tool: str, **arguments: object) -> dict:
        if tool == "get_resume" and arguments["resume_id"] == "master":
            return dict(is_master=True, resume_id="master", resume_data=master)
        if tool == "get_resume" and arguments["resume_id"] == "copy":
            return dict(**draft, resume_data=state["data"])
        if tool == "add_job":
            return dict(job_id="posting")
        if tool == "verify_resume":
            return dict(issues=[], page_count=2, score=dict(overall_score=80, missing_keywords=[]))
        if tool == "check_facts":
            return {}
        raise AssertionError(f"未预期的调用 {tool}")

    def export(resume_id: str, path: Path, settings: dict) -> None:
        sample_pdf(path, 2, " ".join(lines))

    matcher = Mock()
    matcher.call.side_effect = respond
    matcher.tailor.side_effect = tailor
    matcher.pdf.side_effect = export
    return matcher


class JobsDBPrepareTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "env").mkdir()
        self.master_id = root / "env/matcher_id.txt"
        self.master_id.write_text("master", encoding="utf-8")
        self.job = Job("Data Engineer", "Example", "HK", "https://hk.jobsdb.com/job/123",
                       "Quick Apply", "jobsdb", "Build Python data tools. Test SQL imports.",
                       platform_specific_data={"job_id": "123"})
        self.profile = Profile(prefer=["Engineering"], avoid=[], facts={
            "python": Fact(heading="Python tools", detail="Built Python tools.", short="Python",
                           letter="I built Python tools."),
            "sql": Fact(heading="SQL validation", detail="Tested SQL imports.", short="SQL",
                        letter="I tested SQL imports."),
        })
        self.matcher = fake_matcher(self.profile)
        for change in (patch.object(workflow, "ROOT", root),
                       patch.object(workflow, "Matcher", return_value=self.matcher)):
            change.start()
            self.addCleanup(change.stop)
        self.folder = workflow.destination(self.job)
        self.router = Mock()
        review = dict(role="engineering", preference="wanted", eligibility="clear", barrier=None,
                      duties=[dict(quote="@1", fact="python", fit="direct"),
                              dict(quote="@2", fact="sql", fit="direct")], resume="Software", reason="Matched")
        self.router.ask.side_effect = [
            review, review, dict(required_skills=["Python"], preferred_skills=[], keywords=["SQL", "Python"]),
            dict(focus=["sql", "python"], keywords=["SQL", "Python"]),
        ]
        self.verdict = evaluate(self.job, self.profile, self.router)

    def ensure(self) -> str:
        return workflow.ensure_jobsdb_draft(self.job, self.profile, self.verdict, self.router)

    def test_first_run_and_read_only_reuse(self) -> None:
        self.folder.mkdir(parents=True)
        save(self.folder / "assessment.json", {"action": "review"})
        self.assertEqual(self.ensure(), "created")
        original = {file: file.read_bytes() for file in self.folder.iterdir()}
        self.verdict = replace(self.verdict, reason="Different wording")
        self.verdict.assessment.reason = "Rephrased"
        self.matcher.call.reset_mock()
        self.assertEqual(self.ensure(), "reused")
        self.matcher.call.assert_called_once_with("get_resume", resume_id="master")
        self.matcher.tailor.assert_called_once()
        self.matcher.pdf.assert_called_once()
        self.assertEqual(self.router.ask.call_count, 4)
        self.assertEqual(original, {file: file.read_bytes() for file in self.folder.iterdir()})

    def test_language_warning_is_not_a_second_rejection(self) -> None:
        self.verdict = replace(self.verdict, reason="粤语要求需另核对")
        self.assertEqual(self.ensure(), "created")

    def test_cross_domain_uses_sources_without_inventing_direct_fit(self) -> None:
        audit = self.verdict.assessment
        duties = [d.model_copy(update={"fit": "gap", "fact": None}) for d in audit.duties]
        target = audit.model_copy(update={"duties": duties, "technical_duty": duties[0].quote})
        self.verdict = replace(self.verdict, assessment=target, action="stretch", evidence=())
        self.assertEqual(self.ensure(), "created")
        self.assertEqual(self.ensure(), "reused")

    def test_reject_unclear_or_contradictory_verdict_before_any_write(self) -> None:
        original = self.verdict
        for update in (dict(model_called=False), dict(action="review"), dict(evidence=("python",)),
                       dict(assessment=None),
                       dict(assessment=original.assessment.model_copy(update={"eligibility": "check"})),
                       dict(assessment=original.assessment.model_copy(update={"resume": "Chinese"}))):
            self.verdict = replace(original, **update)
            with self.subTest(update=update), self.assertRaises(DocumentCheck):
                self.ensure()
        self.verdict = original
        self.job.description = "A different role."
        with self.assertRaises(DocumentCheck):
            self.ensure()
        self.assertFalse(self.folder.exists())
        self.matcher.call.assert_not_called()

    def test_partial_output_never_restarts(self) -> None:
        self.folder.mkdir(parents=True)
        for name in ("matcher.json", "job.json", "CV.pdf", "Cover-Letter.txt", "source.tmp"):
            path = self.folder / name
            path.write_bytes(b"unfinished")
            with self.subTest(name=name), self.assertRaises(DocumentCheck):
                self.ensure()
            self.assertEqual(path.read_bytes(), b"unfinished")
            path.unlink()
        self.matcher.call.assert_not_called()

    def test_fresh_output_must_be_verified(self) -> None:
        with patch.object(workflow, "prepare_job") as prepare, self.assertRaises(DocumentCheck):
            self.ensure()
        prepare.assert_called_once_with(self.job, self.profile, self.verdict, self.router, "text")
        with patch.object(workflow, "prepare_job", side_effect=RuntimeError("service")), \
                self.assertRaisesRegex(RuntimeError, "service"):
            self.ensure()

    def test_changed_inputs_and_files_stop_without_rewriting(self) -> None:
        self.assertEqual(self.ensure(), "created")
        self.matcher.call.reset_mock()
        for name in ("CV.pdf", "Cover-Letter.txt", "selection.json", "screen.json", "matcher.json",
                     "manifest.json", "job.json"):
            path = self.folder / name
            data = path.read_bytes()
            path.write_bytes(data + b" ")
            with self.subTest(name=name), self.assertRaises(DocumentCheck):
                self.ensure()
            path.write_bytes(data)
        for change in (patch.object(self.job, "description", self.job.description + " More duties."),
                       patch.object(self.job, "title", "Different"), patch.object(self.job, "company", "Other"),
                       patch.object(self.verdict.assessment, "resume", "AI"),
                       patch.object(self.profile.facts["sql"], "detail", "Edited.")):
            with change, self.assertRaises(DocumentCheck):
                self.ensure()
        self.master_id.write_text("other", encoding="utf-8")
        with self.assertRaises(DocumentCheck):
            self.ensure()
        self.matcher.call.assert_not_called()
        self.master_id.write_text("master", encoding="utf-8")
        self.matcher.call.side_effect = None
        self.matcher.call.return_value = dict(resume_id="master", is_master=True, resume_data={"summary": "New"})
        with self.assertRaisesRegex(DocumentCheck, "主简历内容"):
            self.ensure()
        self.matcher.tailor.assert_called_once()


if __name__ == "__main__":
    unittest.main()
