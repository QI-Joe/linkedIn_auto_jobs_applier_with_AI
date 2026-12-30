"""验证放宽后的分档、理由和投递门槛。无需真实浏览器或 API。"""
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from checks.check_panel import PLAN, job
from src.jobsdb.fit import block_reason
from src.panel import pipeline
from src.panel.config import Plan
from src.panel.models import Screen
from src.panel.runner import Pause, Task
from src.panel.screening import Decision, parse_decision, scoring_text
from src.preparation.history import JobHistory


class ScreeningTests(unittest.TestCase):
    def test_category_thresholds(self) -> None:
        for category, score, passed in [
            ("engineering", 3, False), ("engineering", 4, True), ("engineering", 5, True), ("engineering", 6, True), ("engineering", 7, True),
            ("other", 7, False), ("other", 8, True), ("finance", 10, False), ("blocked", 10, False),
        ]:
            value = json.dumps(dict(category=category, score=score, reason="按实际职责评估"))
            self.assertEqual(parse_decision(value).passed, passed, value)

    def test_malformed_responses(self) -> None:
        for bad in ["8", "{}", "null", "not json", '{"score":7,"category":"engineering"}',
                    '{"score":true,"category":"engineering","reason":"OK"}',
                    '{"score":11,"category":"engineering","reason":"OK"}',
                    '{"score":8,"category":"engineering","reason":" "}',
                    '{"score":9,"category":"unknown","reason":"OK"}']:
            with self.assertRaises(ValueError, msg=bad):
                parse_decision(bad)

    def test_role_and_requirement_context(self) -> None:
        for title, description in [
            ("Senior Algorithm Engineer/ Algorithm Engineer", "Build models. 1–3 years of experience."),
            ("AI Engineer (Lead Tech Company)", "Develop web APIs. 2 - 3 years of experience."),
            ("Developer - Leading Asset Manager", "Fluent Cantonese and English are an advantage."),
        ]:
            self.assertFalse(block_reason(title, description), title)
        self.assertTrue(block_reason("Senior Algorithm Engineer", "Design machine learning algorithms."))
        self.assertTrue(block_reason("AI Engineer", "2–3 years of experience. Must have 5 years of Java."))
        self.assertTrue(block_reason("AI Engineer", "Fluent Cantonese preferred. Cantonese required."))

    def test_experience_is_not_a_panel_gate(self) -> None:
        screen = Screen.__new__(Screen)
        screen.client = MagicMock()
        screen.client.llm.invoke.return_value.content = '{"score":6,"category":"engineering","reason":"Python 项目匹配"}'
        for title in ["Senior Software Engineer", "資深工程師", "Staff Engineer", "Principal Developer"]:
            card = job("1")
            card.title = title
            original = "Age 25-35. Class of 2021. Must have 5+ years of experience. 具備至少五年經驗。Build Python APIs."
            card.description = original
            self.assertTrue(screen.evaluate(card).passed)
            system, human = screen.client.llm.invoke.call_args.args[0]
            self.assertIn("Ignore age", system[1])
            self.assertNotIn("About two years", system[1])
            self.assertIn("Build Python APIs", human[1])
            for token in ("25", "2021", "5+", "五年"):
                self.assertNotIn(token, human[1])
            self.assertEqual(card.description, original)
        self.assertEqual(screen.client.llm.invoke.call_count, 4)
        card.title = "Senior Finance Manager"
        self.assertTrue(screen.evaluate(card).passed)
        self.assertEqual(screen.client.llm.invoke.call_count, 5)

    def test_mask_common_formats_but_keep_technology_versions(self) -> None:
        for text in ["至少3年", "6到8年", "3–5 years", "至少十年以上", "年龄：25-35岁",
                     "at least three years", "5 or more years", "aged 32", "6+ yrs", "class of 2025"]:
            self.assertFalse(scoring_text(text).strip(), text)
        self.assertEqual(scoring_text("Python 3 and Java 17"), "Python 3 and Java 17")

    def test_titles_do_not_preempt_real_coding_duties(self) -> None:
        screen = Screen.__new__(Screen)
        screen.client = MagicMock()
        screen.client.llm.invoke.return_value.content = '{"category":"engineering","score":4,"reason":"需开发脚本"}'
        for title in ["AI Investment Analyst", "HR Manager", "AI 理財顧問"]:
            card = job("1")
            card.title = title
            card.description = "Build Python automation for a customer service team. Fluent Cantonese required."
            self.assertTrue(screen.evaluate(card).passed)
        self.assertEqual(screen.client.llm.invoke.call_count, 3)

    def test_delivery_manager_reaches_model_for_both_sites(self) -> None:
        screen = Screen.__new__(Screen)
        screen.client = MagicMock()
        screen.client.llm.invoke.return_value.content = '{"score":6,"category":"engineering","reason":"LLM 集成可迁移"}'
        for title in ["AI Manager", "AI Solutions & Adoption (Assistant Manager)",
                      "Assistant Manager — AI Technical Solutions", "Product Owner",
                      "Senior Product Manager", "數碼產品經理", "解决方案经理", "Project Manager",
                      "AI Product Manager – Financial Services", "IT Manager"]:
            card = job("1")
            card.title = title
            card.description = "Manage a team of engineers. Deliver LLM tools from prototype to rollout."
            for site in ["linkedin", "jobsdb"]:
                card.platform = site
                with self.subTest(title=title, site=site):
                    self.assertTrue(screen.evaluate(card).passed)
        self.assertEqual(screen.client.llm.invoke.call_count, 20)

    def test_delivery_not_a_sales_or_finance_exemption(self) -> None:
        screen = Screen.__new__(Screen)
        screen.client = MagicMock()
        screen.client.llm.invoke.return_value.content = '{"category":"blocked","score":2,"reason":"仅销售或行政"}'
        for title in ["Senior Finance Manager", "Portfolio Manager", "AI Sales Manager", "HR Manager"]:
            card = job("1")
            card.title = title
            card.description = "Use LLM tools for reporting and to speed up staff coordination."
            self.assertFalse(screen.evaluate(card).passed)
        card.title = "AI Solutions Manager"
        card.description = "Deliver a product demo to meet a monthly sales quota."
        self.assertFalse(screen.evaluate(card).passed)
        self.assertEqual(screen.client.llm.invoke.call_count, 5)

    def test_pipeline_audit_before_send(self) -> None:
        for site in ["jobsdb", "linkedin"]:
            with self.subTest(site=site), TemporaryDirectory() as tmp, \
                    patch.object(pipeline.browser, "detail", side_effect=lambda d, t, p, card: card), \
                    patch("src.panel.apply.send", return_value="SUCCESS") as send:
                db = JobHistory(Path(tmp) / "test.db")
                task = Task(Plan.parse(dict(PLAN, platform=site, hours=168, submit=site == "linkedin")), pipeline.cycle)
                task.audit_path = Path(tmp) / "screening" / "audit.jsonl"
                screen = Screen.__new__(Screen)
                screen.client = MagicMock()
                for i in range(4):
                    card = job(str(i))
                    if site == "linkedin":
                        card.platform = site
                        card.link = f"https://www.linkedin.com/jobs/view/{i}"
                        card.apply_method = "Easy Apply"
                    if i == 0:
                        card.apply_method = "Unknown"
                    if i == 1:
                        card.title = "Financial Advisor"
                    response = (dict(category="finance", score=2, reason="金融咨询") if i == 1 else
                                dict(category="engineering", score=3 if i == 2 else 6, reason="Python 可迁移"))
                    screen.client.llm.invoke.return_value.content = json.dumps(response)
                    pipeline.process(task, MagicMock(), db, screen, 1, card, datetime.now(timezone.utc))
                self.assertEqual(screen.client.llm.invoke.call_count, 3)
                self.assertEqual(send.call_count, int(site == "linkedin"))
                rows = [json.loads(line) for line in task.audit_path.read_text(encoding="utf-8").splitlines()]
                self.assertEqual([row["score"] for row in rows], [None, 2, 3, 6])
                self.assertEqual([row["passed"] for row in rows], [False, False, False, True])
                self.assertEqual(rows[-1]["threshold"], 4)
                self.assertNotIn("description", rows[-1])
                self.assertIn("未确认", rows[0]["reason"])
                self.assertIn("金融", rows[1]["reason"])
                score_event = task.events[int(site == "linkedin")]["text"]
                self.assertIn("6/10", score_event)
                self.assertIn("Python 可迁移", score_event)
                task.explain(card, Decision(6, "再次评估", "engineering"))
                state = task.snapshot()
                self.assertEqual((state["unscored"], state["scored"], state["passed"]), (1, 3, 1))

    def test_no_send_on_format_or_audit_failure(self) -> None:
        with TemporaryDirectory() as tmp, patch.object(pipeline.browser, "detail", return_value=job("1")), \
                patch("src.panel.apply.send") as send:
            db = JobHistory(Path(tmp) / "test.db")
            task = Task(Plan.parse(PLAN), pipeline.cycle)
            screen = Screen.__new__(Screen)
            screen.client = MagicMock()
            task.audit_path = Path(tmp)  # 目录无法作为日志文件写入。
            for text in ["9", '{"score":9,"reason":"匹配","category":"engineering"}']:
                screen.client.llm.invoke.return_value.content = text
                with self.assertRaises(Pause):
                    pipeline.process(task, MagicMock(), db, screen, 1, job("1"), datetime.now(timezone.utc))
            send.assert_not_called()
            self.assertEqual(task.snapshot()["scored"], 0)
