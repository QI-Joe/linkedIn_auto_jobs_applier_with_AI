"""用临时 PDF 验证按岗选版，不读取真实投递记录。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from reportlab.pdfgen.canvas import Canvas
import yaml

from src.panel.documents import letter_style, resume_source
from src.panel.resumes import DEFAULT_FILES, available_resumes, select_resume
from src.utils.job import Job


class ResumeTests(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "document_folder"
        self.root.mkdir()
        self.profile = self.root.parent / "env" / "plain_text_resume.yaml"
        self.profile.parent.mkdir()

    def pdf(self, filename: str) -> Path:
        path = self.root / filename
        doc = Canvas(str(path))
        doc.drawString(60, 700, "Demo applicant")
        doc.save()
        return path

    def configure(self, versions: dict) -> None:
        self.profile.write_text(yaml.safe_dump({"resume_versions": versions}), encoding="utf8")

    def pick(self, title: str, description: str = "", suggested: str = "AI") -> tuple[str, str]:
        job = Job(title, "AI Agents Ltd", "", "", "", description=description)
        return select_resume(job, suggested, self.root)

    def test_legacy_files_and_no_implicit_upload(self) -> None:
        self.pdf("Cover Letter.pdf")
        self.pdf("Resume.pdf")
        self.assertEqual(available_resumes(self.root), {})
        with self.assertRaises(FileNotFoundError):
            self.pick("Developer")
        b = self.pdf(DEFAULT_FILES["Software"])
        self.assertEqual(self.pick("Software Engineer")[0], "Software")
        self.assertEqual(self.pick("AI Engineer")[0], "Software")
        self.assertEqual(resume_source("Software", self.root), b)
        with self.assertRaises(FileNotFoundError):
            resume_source("AI", self.root)

    def test_agent_only_in_optional_section(self) -> None:
        self.pdf(DEFAULT_FILES["AI"])
        self.pdf("Agent.pdf")
        desc = "Train neural models. Preferred Qualifications1. Python. Interest in AI agents."
        self.assertEqual(self.pick("Deep Learning Researcher", desc)[0], "AI")

    def test_agent_preference_and_fallback(self) -> None:
        self.pdf(DEFAULT_FILES["Software"])
        self.pdf(DEFAULT_FILES["AI"])
        choice, reason = self.pick("AI Agent Engineer")
        self.assertEqual(choice, "AI")
        self.assertIn("缺少 Agent", reason)
        self.pdf("Agent.pdf")
        self.assertEqual(self.pick("AI Engineer", "Build multi-agent systems")[0], "Agent")
        self.assertEqual(self.pick("智能體開發工程師")[0], "Agent")
        self.assertEqual(self.pick("Agent开发工程师")[0], "Agent")
        self.assertEqual(self.pick("AI工程师", suggested="Software")[0], "AI")
        self.assertEqual(self.pick("Agentic AI Engineer", suggested="Software")[0], "Agent")
        self.assertEqual(self.pick("Backend Engineer", "Support sales agents")[0], "Software")
        self.assertEqual(self.pick("Backend Engineer", "Familiarity with AI agents is a plus.")[0], "Software")
        self.assertEqual(letter_style("Agent", "Agentic AI Engineer"), "A")

    def test_job_specific_selection(self) -> None:
        for filename in DEFAULT_FILES.values():
            self.pdf(filename)
        self.assertEqual(self.pick("AI Engineer", suggested="Software")[0], "AI")
        self.assertEqual(self.pick("Developer", "Maintain full-stack apps.")[0], "Software")
        self.assertEqual(self.pick("Engineer", "Train computer vision models")[0], "AI")
        self.assertEqual(self.pick("工程师", "負責後端開發，需中文溝通")[0], "Software")
        self.assertEqual(self.pick("Developer", suggested="Software")[0], "Software")

    def test_chinese_required(self) -> None:
        self.pdf(DEFAULT_FILES["AI"])
        with self.assertRaisesRegex(FileNotFoundError, "Chinese"):
            self.pick("AI Engineer", "Attach CV in Chinese")
        self.pdf(DEFAULT_FILES["Chinese"])
        self.assertEqual(self.pick("AI Engineer", "請附中文履歷")[0], "Chinese")
        self.assertEqual(self.pick("AI Engineer", suggested="Chinese")[0], "Chinese")

    def test_register_replace_and_keep_original(self) -> None:
        self.pdf(DEFAULT_FILES["AI"])
        new = self.pdf("AI v2.pdf")
        data = self.pdf("data.pdf")
        before = data.read_bytes()
        self.configure({"AI": {"file": new.name},
                        "Data": {"file": data.name, "keywords": ["ETL", "Data Engineer", "C++"]}})
        self.assertEqual(available_resumes(self.root), {"AI": new, "Data": data})
        self.assertEqual(self.pick("Data Engineer")[0], "Data")
        self.assertEqual(self.pick("Developer", "Build etl workflows")[0], "Data")
        self.assertEqual(self.pick("Developer", "Code in C++")[0], "Data")
        self.assertEqual(self.pick("Engineer", "netlify")[0], "AI")
        self.assertEqual(resume_source("Data", self.root).read_bytes(), before)

    def test_invalid_config_and_files(self) -> None:
        self.pdf(DEFAULT_FILES["AI"])
        for filename in ("../other.pdf", r"C:\external.pdf", r"draft\file.pdf", "bad.docx", "x:y.pdf"):
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                self.configure({"Agent": {"file": filename}})
                available_resumes(self.root)
        for terms in ([], [""], "ETL", [1]):
            with self.subTest(terms=terms), self.assertRaises(ValueError):
                self.configure({"Data": {"file": "data.pdf", "keywords": terms}})
                available_resumes(self.root)
        self.configure({"Agent": {"file": "custom.pdf"}})
        with self.assertRaises(FileNotFoundError):
            self.pick("AI Agent Engineer")
        (self.root / "custom.pdf").write_bytes(b"")
        with self.assertRaises(ValueError):
            self.pick("AI Agent Engineer")
