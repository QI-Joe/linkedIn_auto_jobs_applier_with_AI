"""不使用真实账号、简历或模型验证简历选择、文件名与答题规则。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.jobsdb.resume_cache import select_or_upload
from src.panel.answers import duration_choice, months_by_topic, supported_answer
from src.panel.documents import letter_style
from src.panel.screening import parse_decision
from src.preparation.attachments import CacheConflict, UploadRecord, letter_name, resume_name


class MaterialsTests(TestCase):
    def test_original_cover_pdf(self) -> None:
        from src.panel.documents import letter_pdf, LetterCheckError
        from src.utils.job import Job
        job = Job("Engineer", "Example", "Hong Kong", "https://example.org", "Easy Apply")
        with TemporaryDirectory() as temp:
            pdf = Path(temp) / "Cover Letter - Example.pdf"
            text = "Dear Hiring Manager,\n\nI am applying for Engineer at Example.\n\nYours sincerely,\nA Person"
            letter_pdf(job, text, pdf)
            self.assertTrue(pdf.is_file())
            with self.assertRaises(LetterCheckError):
                letter_pdf(job, text.replace("Example", "Other"), pdf)

    def test_full_stack_title(self) -> None:
        profile = {"experience_details": [
            {"position": "Full Stack Software Engineer Intern", "employment_period": "07/2025 - 09/2025"},
            {"position": "Backend Engineer", "employment_period": "10/2025 - Now"}]}
        result = supported_answer("How many years' experience do you have as a full stack developer?",
                                  ["Less than 1 year", "1 year"], "select", profile=profile)
        self.assertEqual(result, "Less than 1 year")

    def test_selection_and_names(self) -> None:
        for name, expected in [(None, "AI"), ("Not sure", "AI"), ("Software", "Software"), ("Chinese", "Chinese")]:
            data = dict(score=8, category="engineering", reason="项目匹配", resume=name)
            self.assertEqual(parse_decision(json.dumps(data)).resume, expected)
        self.assertEqual(letter_style("AI", "Data Engineer"), "D")
        self.assertEqual(letter_style("AI", "Robotics Research"), "A")
        self.assertEqual(letter_style("Software", "Full-stack Developer"), "B")
        self.assertEqual(letter_style("Chinese", "AI"), "F")
        self.assertEqual(resume_name(Path("Resume-123.PDF")), "Resume.pdf")
        self.assertEqual(letter_name("Example Ltd."), "Cover Letter - Example Ltd.pdf")
        self.assertEqual(letter_name("A / B: 香港"), "Cover Letter - A B 香港.pdf")
        self.assertEqual(letter_name("   "), "Cover Letter.pdf")

    def test_two_versions_with_same_name(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "Resume.pdf"
            driver = Mock()
            rows = {}
            driver.find_elements.side_effect = lambda *_: [x[0] for x in rows.values()]
            driver.find_element.side_effect = lambda by, key: rows[key][1]

            def select(key: str) -> None:
                for row_id, (_, radio) in rows.items():
                    radio.is_selected.return_value = row_id == key

            def upload() -> None:
                key = f"12345678-1234-1234-abcd-{len(rows):012d}"
                label, radio = Mock(), Mock()
                rows[key] = label, radio
                label.text = "Resume.pdf"
                label.get_attribute.return_value = key
                label.click.side_effect = lambda: select(key)
                radio.get_attribute.side_effect = {"type": "radio", "value": key}.get
                radio.is_enabled.side_effect = iter([False] + [True] * 100)
                select(key)

            source.write_bytes(b"AI")
            first = select_or_upload(driver, source, upload, False, root)
            source.write_bytes(b"Software")
            second = select_or_upload(driver, source, upload, False, root)
            self.assertNotEqual(first, second)
            source.write_bytes(b"AI")
            self.assertEqual(select_or_upload(driver, source, upload, False, root), first)
            self.assertEqual(len(rows), 2)
            del rows[first]
            with self.assertRaises(CacheConflict):
                select_or_upload(driver, source, upload, False, root)
            self.assertEqual(len(rows), 1)

    def test_uncertain_upload_not_repeated(self) -> None:
        with TemporaryDirectory() as temp:
            source = Path(temp) / "Resume.pdf"
            source.write_bytes(b"example")
            record = UploadRecord("linkedin", source, Path(temp))
            record.reserve()
            with self.assertRaises(CacheConflict):
                record.reserve()

    def test_no_overlap_or_duration_roundup(self) -> None:
        spans = [dict(position="AI Engineer", employment_period=period)
                 for period in ["01/2022 - 02/2023", "08/2022 - 09/2023"]]
        self.assertEqual(months_by_topic(spans)["ai engineering"], 20)
        self.assertEqual(duration_choice(20, ["1 year", "2 years"]), "1 year")
        self.assertEqual(duration_choice(2, ["Less than 1 year", "1 year"]), "Less than 1 year")
        self.assertIsNone(duration_choice(10, ["1 year", "No experience"]))
        self.assertIsNone(duration_choice(0, ["No experience", "1 year"]))

    @patch("src.panel.answers.evidence", return_value=({"python", "javascript"}, {"ai engineering": 34}))
    def test_skills_and_duration(self, _: Mock) -> None:
        options = ["Java", "Python", "JavaScript", "None of these"]
        self.assertEqual(supported_answer("Which of the following programming languages have you used?",
                                          options, "checkbox"), ["Python", "JavaScript"])
        self.assertIsNone(supported_answer("Which of the following tools have you mastered?", options, "checkbox"))
        self.assertIsNone(supported_answer("Do you have experience using Java?", ["Yes", "No"], "radio"))
        self.assertEqual(supported_answer("Do you have experience using Python?", ["Yes", "No"], "radio"), "Yes")
        self.assertEqual(supported_answer("How many years of AI Engineering experience do you have?",
                                          ["1 year", "2 years", "3 years"], "select"), "2 years")
        self.assertIsNone(supported_answer("How many years of full-time AI Engineering experience do you have?",
                                           ["1 year", "2 years"], "select"))
