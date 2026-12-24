"""复现工作台材料调用失败和 JobsDB 文本题。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from requests import Timeout
from src.harness.router import Budget, Router
from src.jobsdb.draft import pick_answers


class RecoveryTests(TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.budget = Budget(Path(temp.name) / "billing.sqlite3")

    @patch("src.harness.router.api_key", return_value="sample")
    @patch("src.harness.router.requests.post")
    def test_retry_letter_and_keep_both_reservations(self, post: Mock, key: Mock) -> None:
        reply = Mock(status_code=200)
        reply.json.return_value = dict(usage={"cost": 0.00001}, choices=[
            dict(finish_reason="stop", message={"content": '{"result":"ok"}'})])
        post.side_effect = [Timeout(), reply]
        result = Router(self.budget, retries=1).ask("letter", "test", {})
        self.assertEqual(result["result"], "ok")
        self.assertEqual(self.budget.report()["requests"], 2)
        self.assertGreater(self.budget.report()["pending_usd"], 0)

    @patch("src.harness.router.api_key", return_value="sample")
    @patch("src.harness.router.requests.post")
    def test_do_not_retry_payment_error(self, post: Mock, key: Mock) -> None:
        post.return_value.status_code = 402
        with self.assertRaisesRegex(RuntimeError, "402"):
            Router(self.budget, retries=1).ask("extract", "test", {})
        self.assertEqual(post.call_count, 1)

    def test_text_and_numeric_fields(self) -> None:
        questions = [dict(question="Project?", field="questionnaire.1", type="textarea", options=[]),
                     dict(question="Years?", field="questionnaire.2", type="number", options=[])]
        self.assertEqual(pick_answers(questions, {"Project?": "Built a model.", "Years?": "2"}),
                         [["Built a model."], ["2"]])
        for number in ("many", "-1", "1\n2"):
            with self.assertRaises(ValueError):
                pick_answers(questions, {"Project?": "Built a model.", "Years?": number})


    def test_jobsdb_supplement_and_sources(self) -> None:
        from src.panel.profile_answers import jobsdb_answers
        profile = {"application_preferences": {"skill_years": {"ai engineering": 2}},
                   "experience_details": [{"position": "Research Assistant",
                                           "key_responsibilities": ["Built a blockchain simulator in Go."]}]}
        questions = [dict(question="How many years of experience as an AI Engineer?", type="number", options=[]),
                     dict(question="您有多少年人工智能工程师的相关经验？", type="select", options=["1 year", "2 years"]),
                     dict(question="Describe a blockchain project.", type="textarea", options=[], maxlength="100"),
                     dict(question="Do you agree to the terms?", type="radio", options=["Yes", "No"])]
        # 用户已确认 AI 工程年限，中英文等价问法不必送模型。
        ask = Mock(return_value='{"answer":"I built a blockchain simulator in Go.","evidence":[0]}')
        report = Mock()
        with patch("src.panel.profile_answers.load_profile", return_value=profile):
            values = jobsdb_answers(questions, ask=ask, report=report)
        self.assertEqual(list(values.values()), ["2", "2 years", "I built a blockchain simulator in Go."])
        ask.assert_called_once()
        self.assertEqual(report.call_count, 4)
        self.assertEqual(ask.call_args.args[1]["facts"][0]["id"], 0)

    def test_tenure_no_upgrading_or_unrecognized_number(self) -> None:
        from src.panel.answer_fallback import supplement
        profile = {"application_preferences": {"skill_years": {"ai engineering": 2}}}
        ask = Mock(return_value='{"topic":"ai engineering"}')
        self.assertIsNone(supplement(profile, "您有多少年全职人工智能工程师经验？", [], "number", ask))
        ask.reset_mock()
        self.assertIsNone(supplement(profile, "3 years of AI engineering and legal status?", [], "number", ask))
        ask.assert_not_called()
        ask.return_value = '{"topic":"ai engineering","answer":3}'
        self.assertIsNone(supplement(profile, "您有多少年人工智能工程师经验？", [], "number", ask))

    @patch("src.jobsdb.resume_cache.resume_rows", return_value={})
    def test_same_remote_id_for_two_files_blocks_reuse(self, rows: Mock) -> None:
        from src.jobsdb.resume_cache import select_or_upload
        from src.preparation.attachments import UploadRecord, CacheConflict
        with TemporaryDirectory() as temp:
            source = Path(temp) / "Resume.pdf"
            for content in [b"AI", b"Software"]:
                source.write_bytes(content)
                record = UploadRecord("jobsdb", source, Path(temp))
                record.reserve()
                record.confirm("12345678-1234-1234-abcd-000000000001")
            upload = Mock()
            with self.assertRaisesRegex(CacheConflict, "多个本地版本"):
                select_or_upload(Mock(), source, upload, False, Path(temp))
            upload.assert_not_called()

    @patch("src.jobsdb.resume_cache.verify_pdf")
    @patch("src.jobsdb.resume_cache.resume_rows")
    def test_interrupted_resume_recovered_only_after_download(self, rows: Mock, verify: Mock) -> None:
        from src.jobsdb.resume_cache import select_or_upload
        from src.preparation.attachments import UploadRecord, CacheConflict
        with TemporaryDirectory() as temp:
            source = Path(temp) / "Resume.pdf"
            source.write_bytes(b"AI")
            record = UploadRecord("jobsdb", source, Path(temp))
            record.reserve()
            upload = Mock()
            key = "12345678-1234-1234-abcd-000000000001"
            radio = Mock()
            radio.is_selected.return_value = True
            rows.return_value = {key: (Mock(), radio)}
            verify.return_value = False
            with self.assertRaises(CacheConflict):
                select_or_upload(Mock(), source, upload, False, Path(temp))
            self.assertFalse(record.identifier())
            verify.return_value = True
            self.assertEqual(select_or_upload(Mock(), source, upload, False, Path(temp)), key)
            self.assertEqual(record.identifier(), key)
            upload.assert_not_called()

    def test_executive_department_building_requires_review(self) -> None:
        from src.harness.screen import evaluate
        router = Mock()
        job = Mock(title="CTO", description="Build and manage teams of engineers. Own the roadmap.")
        self.assertEqual(evaluate(job, Mock(), router).action, "review")
        router.ask.assert_not_called()

    def test_no_narrow_stack_to_general_tenure(self) -> None:
        from src.panel.answer_fallback import supplement
        profile = {"application_preferences": {"skill_years": {"backend engineering": 2}}}
        ask = Mock(return_value='{"topic":"backend engineering"}')
        for role in ["Golang Backend Engineer", "Backend Developer in Finance", "Java Backend Developer"]:
            question = f"How many years' experience do you have as a {role}?"
            self.assertIsNone(supplement(profile, question, ["2 years"], "select", ask))
        ask.assert_not_called()

    def test_mandatory_delivered_public_projects(self) -> None:
        from src.harness.screen import evaluate
        router = Mock()
        job = Mock(title="Software Engineer", description="Mandatory requirements: At least 2 years "
                   "experience in delivering AI applications for HK Government projects.")
        self.assertEqual(evaluate(job, Mock(facts={}), router).action, "review")
        router.ask.assert_not_called()
