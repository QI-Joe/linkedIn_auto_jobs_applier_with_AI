import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from src.linkedin.review import verified_letter_text
from src.panel.preview import Preview


class Recovery(unittest.TestCase):
    def test_dual_letter_entry(self) -> None:
        field = Mock(title="Cover letter", kind="textarea")
        field.matches.return_value = True
        values = [(field, "current letter")]
        self.assertTrue(verified_letter_text(values))
        self.assertFalse(verified_letter_text(values * 2))
        self.assertFalse(verified_letter_text([(field, " ")]))
        field.matches.return_value = False
        self.assertFalse(verified_letter_text(values))
        field.title = "Summary"
        field.matches.return_value = True
        self.assertFalse(verified_letter_text(values))

    def test_archive_same_job_only(self) -> None:
        p = Preview("linkedin")
        driver = Mock(current_url="https://www.linkedin.com/jobs/view/123/apply/")
        driver.find_elements.return_value = []
        driver.execute_cdp_cmd.return_value = {"data":"YWJj"}
        with TemporaryDirectory() as folder, patch('src.panel.preview.__file__', str(Path(folder)/'src/panel/preview.py')):
            self.assertTrue(p.archive(driver, 'batch', '123', 'failure'))
            self.assertFalse(p.archive(driver, 'batch', '321', 'failure'))
            self.assertFalse(p.archive(driver, '../bad', '123', 'failure'))
            driver.current_url = "https://www.linkedin.com/jobs/search-results/?currentJobId=123"
            self.assertFalse(p.archive(driver, 'batch', '123', 'receipt'))
            self.assertFalse(p.archive(driver, 'batch', '234', 'detail'))
            self.assertTrue(p.archive(driver, 'batch', '123', 'detail'))
            driver.current_url = "https://www.linkedin.com/jobs/view/123/apply/"
            driver.find_elements.return_value = [Mock()]
            self.assertFalse(p.archive(driver, 'batch', '123', 'receipt'))
            self.assertEqual(len(list(Path(folder).rglob('*.jpg'))), 2)
