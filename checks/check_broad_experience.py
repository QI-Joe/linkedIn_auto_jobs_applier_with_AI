"""同一个虚构岗位可由模型判定为不同范围，验证无本地岗位词表介入。"""
import json
from unittest import TestCase
from unittest.mock import Mock

from src.harness.router import TemporaryFailure
from src.linkedin.field_spec import FieldSpec
from src.panel.experience_review import decide


YEAR = "How many years of Orbit Ops experience do you have?"
MONTH = "How many months of Orbit Ops experience do you have?"


def reply(scope: str, answer: str | int | None, months: int | None = None) -> str:
    return json.dumps(dict(scope=scope, answer=answer, months=months))


class DurationTests(TestCase):
    def answer(self, first: str, second: str, title: str = YEAR,
               options: list[str] | None = None) -> str | None:
        field = FieldSpec(title, "select" if options else "number", options or [])
        ask = Mock(side_effect=[first, second])
        return decide({}, field, ask)[0]

    def test_estimates_without_exact_job_and_both_orders(self) -> None:
        for scope, low, high in (("related", 1, 2), ("close", 2, 4)):
            for a, b in ((low, high), (high, low)):
                self.assertEqual(self.answer(reply(scope, a), reply(scope, b)), str(high))
            self.assertEqual(self.answer(reply(scope, low), reply(scope, high + 1)), str(low))

    def test_invalid_first_or_second_does_not_throw_away_a_good_answer(self) -> None:
        valid = reply("close", "3")
        for bad in ("{", "null", reply("close", None), reply("close", 8),
                    '{"scope":"close","answer":4,"reasonable":false}'):
            self.assertEqual(self.answer(valid, bad), "3")
            self.assertEqual(self.answer(bad, valid), "3")

    def test_months_and_years_preserve_the_actual_input(self) -> None:
        self.assertEqual(self.answer(reply("related", 18), reply("related", 14), MONTH), "18")
        self.assertEqual(self.answer(reply("close", "2.5"), reply("related", 2)), "2.5")
        self.assertEqual(self.answer(reply("related", None), reply("close", None), MONTH), "12")

    def test_higher_band_and_wrong_codes(self) -> None:
        choices = ["3–4 years", "1–2 years", "No experience"]
        self.assertEqual(self.answer(reply("close", "A", 39), reply("related", "B", 23),
                                     options=choices), "3–4 years")
        self.assertEqual(self.answer(reply("close", "Z", 48), reply("related", "B", 21),
                                     options=choices), "1–2 years")

    def test_fallback_only_for_ai_identified_roles(self) -> None:
        for scope in ("close", "related"):
            empty = reply(scope, None)
            self.assertEqual(self.answer(empty, "bad"), "1")
            self.assertEqual(self.answer(empty, reply("other", None)), "1")
            self.assertIsNone(self.answer(empty, reply("specific", None)))
            self.assertEqual(self.answer(empty, empty, options=["3 years", "1 year"]), "1 year")
            self.assertEqual(self.answer(empty, empty, options=["3 years", "1+ years"]), "1+ years")
            self.assertEqual(self.answer(empty, empty, options=["2-4 years", "0-1 year"]), "0-1 year")
            self.assertIsNone(self.answer(empty, empty, options=["3+ years", "No experience"]))
        for scope in ("other", "specific"):
            self.assertIsNone(self.answer(reply(scope, None), reply(scope, None)))
        self.assertIsNone(self.answer("bad", "bad"))

    def test_mislabeled_option_cannot_win(self) -> None:
        for label in ("5+ years", "5 years or more", "No experience"):
            self.assertEqual(self.answer(reply("close", "A", 48), reply("close", "B", 36),
                                         options=[label, "3 years"]), "3 years")

    def test_units_without_role_dictionary(self) -> None:
        empty = reply("related", None)
        self.assertEqual(self.answer(empty, empty, "你有多少個月的開發經驗？"), "12")
        self.assertEqual(self.answer(empty, empty, "How many years as a developer?"), "1")
        field = FieldSpec(MONTH, "number", [], minimum="", maximum="")
        self.assertEqual(decide({}, field, Mock(return_value=empty))[0], "12")

    def test_recoverable_model_failure_and_field_minimum(self) -> None:
        spec = FieldSpec(YEAR, "number", [], minimum="2", maximum="4")
        ask = Mock(side_effect=[reply("related", None), TemporaryFailure("service")])
        self.assertIsNone(decide({}, spec, ask)[0])
        ask = Mock(side_effect=[TemporaryFailure("service"), reply("close", 3)])
        self.assertEqual(decide({}, spec, ask)[0], "3")
