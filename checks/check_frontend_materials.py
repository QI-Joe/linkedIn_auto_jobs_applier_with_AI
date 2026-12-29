"""本地文件变化、不同站点和页面上的同名文件。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from lxml import html

from src.frontend.materials import recommendation, saved_resumes


class MaterialTests(TestCase):
    def test_cache(self) -> None:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pdf = folder / "A.pdf"
            pdf.write_bytes(b"test1")
            row = dict(id="1234567890123456", title="AI Engineer", company="A", location="Hong Kong",
                       description="Build AI tools", url="https://hk.indeed.com/viewjob?jk=1234567890123456")
            with patch("src.frontend.materials.available_resumes",return_value={"AI":pdf}), patch(
                    "src.frontend.materials.select_resume", return_value=("AI","AI match")) as select:
                self.assertFalse(recommendation("indeed",row,folder)["cached"])
                self.assertTrue(recommendation("indeed",row,folder)["cached"])
                self.assertEqual(select.call_count,1)
                pdf.write_bytes(b"test2")
                self.assertFalse(recommendation("indeed",row,folder)["cached"])
                row["description"] = "Build agents"
                self.assertFalse(recommendation("indeed",row,folder)["cached"])
                row["url"] = "https://jobs.ctgoodjobs.hk/job/1234567890123456/ai"
                self.assertFalse(recommendation("ctgoodjobs",row,folder)["cached"])
                with self.assertRaises(ValueError):
                    recommendation("ctgoodjobs",dict(row,id="../bad"),folder)

    @patch("src.frontend.materials.available_resumes",return_value={"AI":Path("example.pdf")})
    def test_name_is_only_a_hint(self, files: object) -> None:
        root = html.document_fromstring("""
        <label><input type=radio checked>example.pdf</label>
        <label><input type=radio>Upload new CV</label>
        <select name="resume"><option selected>other.pdf</option></select>
        <select name="city"><option>Central</option></select>""")
        rows = saved_resumes(root)
        self.assertEqual([(r["version"],r["selected"]) for r in rows],[("AI",True),("",True)])
        self.assertNotIn("pdf",str(rows))
