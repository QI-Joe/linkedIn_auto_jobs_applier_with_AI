"""不接触真实账号，检查 JobsDB 材料与工作台之间的边界。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from checks.check_harness_materials import sample_pdf
from src.harness.prepare import job_identity, save
from src.jobsdb.text_application import DocumentCheck, job_documents, write_letter
from src.panel.apply import jobsdb
from src.preparation.materials import digest
from src.utils.job import Job


class TextApplicationTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        destination = patch("src.jobsdb.text_application.destination", return_value=self.folder)
        destination.start()
        self.addCleanup(destination.stop)
        self.job = Job("Data Engineer", "Example", "HK", "https://hk.jobsdb.com/job/123",
                       "Quick Apply", "jobsdb", "Build import tools and validate reports.",
                       platform_specific_data={"job_id": "123"})
        self.screen = {"action": "strong", "evidence": ["tools"], "audit": {
            "preference": "wanted", "eligibility": "clear", "barrier": None}}
        self.body = "Dear Example,\n\nI am applying for the Data Engineer role.\n\nDemo"
        self.resume = self.folder / "CV.pdf"
        self.letter = self.folder / "Cover-Letter.txt"
        self.record = self.folder / "manifest.json"
        self.letter.write_bytes(self.body.encode("utf-8"))
        sample_pdf(self.resume, 2, "Built import tools.")
        self.seal()

    def seal(self) -> None:
        save(self.folder / "screen.json", self.screen)
        self.manifest = dict(**job_identity(self.job), status="draft", submitted=False, letter="text",
                             cv=dict(passed=True, pages=[{}, {}]),
                             screen_sha256=digest(self.folder / "screen.json"),
                             files={p.name: digest(p) for p in (self.resume, self.letter)})
        save(self.record, self.manifest)

    def test_exact_pair_only(self) -> None:
        self.assertEqual(job_documents(self.job), (self.resume, self.body))
        self.job.description += " Additional duties."
        with self.assertRaisesRegex(DocumentCheck, "岗位原文"):
            job_documents(self.job)

    def test_missing_package_blocks_before_opening_form(self) -> None:
        self.record.unlink()
        with patch("src.panel.apply.open_draft") as open_form, \
                patch("src.harness.application.destination", return_value=self.folder), \
                patch("src.harness.application.resume_source", return_value=self.resume):
            with self.assertRaisesRegex(DocumentCheck, "manifest.json"):
                jobsdb(Mock(), Mock(), self.job, Mock(), Mock(), "AI")
            open_form.assert_not_called()
        save(self.folder / "assessment.json", {"action": "review"})
        with self.assertRaisesRegex(DocumentCheck, "assessment.json"):
            job_documents(self.job)

    def test_unconfirmed_or_preview_only_stays_local(self) -> None:
        for key, value in (("status", "preview_only"), ("submitted", True), ("letter", "required")):
            with self.subTest(key=key), self.assertRaises(DocumentCheck):
                save(self.record, {**self.manifest, key: value})
                job_documents(self.job)
        for item in ({"action": "review"}, {"evidence": []}, {"audit": {"eligibility": "check"}},
                     {"reason": "粤语要求需另核对，待确认"}):
            with self.subTest(item=item), self.assertRaises(DocumentCheck):
                original = self.screen
                self.screen = dict(original, **item)
                self.seal()
                self.screen = original
                job_documents(self.job)

    def test_new_assessment_cannot_be_overridden_by_old_draft(self) -> None:
        save(self.folder / "assessment.json", dict(action="review"))
        with self.assertRaisesRegex(DocumentCheck, "不同的复核"):
            job_documents(self.job)

    def test_changed_files_do_not_match(self) -> None:
        for file in (self.resume, self.letter, self.folder / "screen.json"):
            with self.subTest(file=file.name):
                original = file.read_bytes()
                file.write_bytes(original + b" ")
                with self.assertRaises(DocumentCheck):
                    job_documents(self.job)
                file.write_bytes(original)

    def test_actual_page_count_and_control_characters(self) -> None:
        self.letter.write_bytes((self.body + "\t").encode("utf-8"))
        self.seal()
        with self.assertRaisesRegex(DocumentCheck, "异常字符"):
            job_documents(self.job)
        sample_pdf(self.resume, 1, "Only one page")
        self.seal()
        with self.assertRaisesRegex(DocumentCheck, "页数"):
            job_documents(self.job)

    def test_existing_text_and_max_length_are_respected(self) -> None:
        driver = Mock(current_url="https://hk.jobsdb.com/job/123/apply")
        box = Mock()
        box.get_attribute.return_value = None
        driver.find_elements.return_value = [box]
        for existing, size in (("Existing letter", 1000), ("", 5)):
            box.get_property.side_effect = {"value": existing, "maxLength": size}.get
            with self.assertRaises(DocumentCheck):
                write_letter(driver, "123", self.body)
        box.send_keys.assert_not_called()
        box.clear.assert_not_called()


if __name__ == "__main__":
    unittest.main()
