import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from src.jobsdb.resume_cache import match_cached


class ResumeCacheTests(unittest.TestCase):
    def test_local_bytes_and_unique_visible_name(self) -> None:
        with TemporaryDirectory() as temp:
            base = Path(temp)
            cv = base / "Resume-new.pdf"
            cv.write_bytes(b"v1")
            old = base / "job-previous"
            old.mkdir()
            file = old / "Resume-previous.pdf"
            file.write_bytes(b"v2")
            self.assertIsNone(match_cached(cv, base, [file.name]))
            file.write_bytes(b"v1")
            self.assertEqual(match_cached(cv, base, [file.name]), file)
            self.assertIsNone(match_cached(cv, base, ["Resume.pdf", file.name + ".bak"]))
            self.assertIsNone(match_cached(cv, base, [file.name, file.name]))

    def test_logged_in_applied_notice_overrides_initial_link(self) -> None:
        from unittest.mock import Mock
        from src.jobsdb.scraper import apply_link
        panel = Mock()
        panel.text = "Engineer\nYou applied on 17 Dec 2026"
        panel.find_elements.return_value = [Mock()]
        self.assertIsNone(apply_link(panel))
        panel.find_elements.assert_not_called()


class LinkedInCacheTests(unittest.TestCase):
    def test_cached_digest_and_selected_state(self) -> None:
        from unittest.mock import Mock, patch
        from src.linkedin.resume_cache import select_saved
        radio, row, label, driver = Mock(), Mock(), Mock(), Mock()
        radio.get_attribute.return_value = label.get_attribute.return_value = "r"
        radio.is_selected.return_value = False
        label.click.side_effect = lambda: setattr(radio.is_selected, "return_value", True)
        row.find_elements.return_value = [label]
        item = ("renamed.pdf", radio, row)
        with patch("src.linkedin.resume_cache.resume_rows") as rows, \
             patch("src.linkedin.resume_cache.remote_digest") as remote:
            args = (driver, Mock(), Path("Resume.pdf"), "abc")
            rows.return_value = [item, item]
            self.assertFalse(select_saved(*args))
            remote.assert_not_called()
            rows.return_value = [("Resume.pdf", radio, row)]
            remote.return_value = "different"
            self.assertFalse(select_saved(*args))
            label.click.assert_not_called()
            remote.return_value = "abc"
            self.assertEqual(select_saved(*args), "Resume.pdf")
            label.click.assert_called_once()

    def test_switch_rechecks_current_card_after_linkedin_redraw(self) -> None:
        from unittest.mock import Mock, patch
        from selenium.common.exceptions import StaleElementReferenceException
        from src.linkedin.resume_cache import select_saved

        old, target, replacement = Mock(), Mock(), Mock()
        label, driver, dialog = Mock(), Mock(), Mock()
        target.get_attribute.return_value = label.get_attribute.return_value = "r"
        target.is_selected.return_value = False
        old.is_selected.return_value = replacement.is_selected.return_value = True
        previous, candidate, current = Mock(), Mock(), Mock()
        candidate.find_elements.return_value = [label]
        original = ("Resume.pdf", old, previous)
        desired = ("Resume.pdf", target, candidate)
        rebuilt = ("Resume.pdf", replacement, current)
        with patch("src.linkedin.resume_cache.resume_rows") as rows, \
             patch("src.linkedin.resume_cache.remote_digest") as remote, \
             patch("src.linkedin.resume_cache.before_action"):
            # 同名旧文件、两个同时选中、重绘期间失效，都必须等待。
            rows.side_effect = [[original, desired], [original], [original, rebuilt],
                                StaleElementReferenceException(), [rebuilt]]
            remote.side_effect = lambda d, card: "old" if card is previous else "agent"
            self.assertEqual(select_saved(driver, dialog, Path("Resume.pdf"), "agent"), "Resume.pdf")
            label.click.assert_called_once()
            self.assertEqual(rows.call_count, 5)
            remote.assert_called_with(driver, current)

    def test_unknown_digest_does_not_allow_another_upload(self) -> None:
        from unittest.mock import Mock, patch
        from src.linkedin.resume_cache import select_saved
        from src.preparation.attachments import CacheConflict

        row = ("Resume.pdf", Mock(), Mock())
        with patch("src.linkedin.resume_cache.resume_rows", return_value=[row]), \
             patch("src.linkedin.resume_cache.remote_digest", return_value=""):
            with self.assertRaisesRegex(CacheConflict, "未重复上传"):
                select_saved(Mock(), Mock(), Path("Resume.pdf"), "abc")

    def test_panel_keeps_other_versions_out_of_linkedin(self) -> None:
        from unittest.mock import Mock
        from src.panel.apply import linkedin, Review

        for choice in ("Chinese", "Data"):
            result = linkedin(Mock(), Mock(), Mock(), Mock(), Mock(), choice)
            self.assertIsInstance(result, Review)
            self.assertIn("未上传", result.reason)

    def test_settings_accepts_label_or_button_only_for_unique_pdf_field(self) -> None:
        from unittest.mock import Mock
        from src.linkedin.resume_cache import _settings_upload

        driver, trigger, field = Mock(), Mock(), Mock()
        trigger.text = "Upload resume"
        trigger.get_attribute.return_value = "cv"
        field.get_attribute.side_effect = {"id": "cv", "accept": "application/pdf"}.get
        for tag in ("label", "button"):
            trigger.tag_name = tag
            driver.find_elements.side_effect = [[trigger], [field]]
            self.assertIs(_settings_upload(driver), field)
        trigger.tag_name = "label"
        trigger.get_attribute.return_value = "other"
        driver.find_elements.side_effect = [[trigger], [field]]
        self.assertFalse(_settings_upload(driver))
        driver.find_elements.side_effect = [[trigger], [field, Mock()]]
        self.assertFalse(_settings_upload(driver))

    def test_retry_may_save_only_before_upload_reserved(self) -> None:
        from unittest.mock import Mock, patch
        from src.panel.apply import linkedin
        from src.preparation.attachments import UploadRecord

        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "AI.pdf"
            source.write_bytes(b"demo")
            task, job, db = Mock(), Mock(), Mock()
            task.id = "linkedin-retry-test"
            db.path = root / "history.sqlite3"
            task.retry_id = job.get_platform_data.return_value = "123"
            with patch("src.panel.apply.resume_source", return_value=source), \
                 patch("src.panel.apply.LinkedInAnswers"), patch("src.panel.apply.load_answers"), \
                 patch("src.panel.apply.review", return_value="NEEDS_REVIEW") as review:
                linkedin(Mock(), db, job, Mock(), task, "AI")
                self.assertFalse(review.call_args.kwargs["cache_only"])
                self.assertTrue(review.call_args.kwargs["trace"].verify_retry)
                UploadRecord("linkedin", source, root / "resume_versions").reserve()
                linkedin(Mock(), db, job, Mock(), task, "AI")
                self.assertTrue(review.call_args.kwargs["cache_only"])
