"""按钮重绘时只能重新定位同一问题页的前进控件。"""
from unittest import TestCase
from unittest.mock import Mock, patch

from src.linkedin.questions import Question
from src.linkedin.profile_cards import check_cards
from src.linkedin.review import ready_forward
from src.linkedin.scraper import changed_step


class TransitionTests(TestCase):
    def test_profile_steps_have_distinct_keys_without_input_fields(self) -> None:
        from src.linkedin.scraper import step_key
        box = Mock()
        box.get_attribute.return_value = None
        button = Mock(text="Add work experience")
        box.find_elements.side_effect = lambda by, value: [button] if value == "button" else []
        box.text = "Work experience\nYour title\nEngineer\nAdd work experience"
        previous = step_key(box, "Next")
        with patch("src.linkedin.scraper.dialog_step", return_value=(box, "Next", Mock())):
            self.assertFalse(changed_step(Mock(), previous))
            button.text = "Add education"
            box.text = "Education\nSchool\nExample University\nAdd education"
            self.assertTrue(changed_step(Mock(), previous))
            button.text = "Next"
            self.assertFalse(changed_step(Mock(), previous))

    def test_only_verified_saved_history_continues(self) -> None:
        profile = {"experience_details": [dict(position="Engineer", company="Example", employment_period="08/2025 - Now")],
                   "education_details": [dict(institution="Example University", education_level="Master of Science",
                                              start_date="09/2024", year_of_completion=2025, month_of_completion=11)]}
        work = "Your title\nEngineer\nCompany\nExample\nDates of employment\n8\n/\n2025\n - \nPresent\nCity\nN/A"
        school = "School\nExample University\nDegree\nMaster of Science\nDates attended\n9 / 2024 - 11 / 2025"
        self.assertEqual(check_cards("Work experience", work, profile), "")
        self.assertEqual(check_cards("Work experience", work.replace("8\n/\n2025\n - \nPresent", "8 / 2025 - Present"), profile), "")
        self.assertEqual(check_cards("Education", school, profile), "")
        for bad in (work.replace("8", "12"), work.replace("Engineer", "Manager"), work + "\n" + work, ""):
            self.assertTrue(check_cards("Work experience", bad, profile))
        for bad in (school.replace("11 /", "7 /"), school.replace("11 / 2025", "Present"),
                    school.replace("Master of Science", "Master of Arts")):
            self.assertTrue(check_cards("Education", bad, profile))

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
