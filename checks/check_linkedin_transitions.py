"""按钮重绘时只能重新定位同一问题页的前进控件。"""
from unittest import TestCase
from unittest.mock import Mock, patch

from src.linkedin.questions import Question
from src.linkedin.review import ready_forward
from src.linkedin.scraper import changed_step


class TransitionTests(TestCase):
    def test_legal_but_changed_answers_are_rejected(self) -> None:
        for kind, planned, actual in [
            ("radio", "Yes", "No"), ("text", "abc", "def"), ("select", "UK", "HK"),
            ("checkbox", ["Python", "Java"], ["Python"]), ("number", "2", "5"),
        ]:
            with self.subTest(kind=kind):
                question = Question("Test", kind, Mock(), [], [])
                with patch.object(question, "current", return_value=actual):
                    self.assertFalse(question.matches(planned))
                with patch.object(question, "current", return_value=planned):
                    self.assertTrue(question.matches(planned))

    def test_replace_only_same_step(self) -> None:
        driver, dialog, old, new, field = Mock(), Mock(), Mock(), Mock(), Mock()
        key = ("Next", "Years?")
        for mode in ("same", "new_dialog", "new_field", "new_prompt", "invalid", "submit", "disabled"):
            with self.subTest(mode=mode), patch("src.linkedin.review.scraper") as page, \
                    patch("src.linkedin.review.action_ready", side_effect=[False, mode != "disabled"]):
                box = Mock() if mode == "new_dialog" else dialog
                label = "Submit application" if mode == "submit" else "Next"
                page.dialog_step.return_value = (box, label, new)
                page.step_key.return_value = ("Next", "Months?") if mode == "new_prompt" else key
                page.needs_input.return_value = mode == "invalid"
                dialog.find_elements.return_value = [Mock()] if mode == "new_field" else [field]
                target = ready_forward(driver, dialog, "Next", old, key, [field])
                self.assertIs(target, new if mode == "same" else None)
        old.click.assert_not_called()
        new.click.assert_not_called()

    def test_never_relocate_submit(self) -> None:
        with patch("src.linkedin.review.action_ready") as wait:
            self.assertIsNone(ready_forward(Mock(), Mock(), "Submit application", Mock(), (), []))
            wait.assert_not_called()

    def test_ignore_loading_and_empty_dialog(self) -> None:
        box = Mock()
        box.text = "Loading"
        box.find_elements.return_value = []
        with patch("src.linkedin.scraper.dialog_step", return_value=(box, "Next", Mock())):
            for busy in ("true", None):
                box.get_attribute.return_value = busy
                self.assertFalse(changed_step(Mock(), ("Next", "Years?")))
