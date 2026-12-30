"""覆盖工作台两站、原始 CV、人工标注和两次独立模型调用。全部离线。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from src.linkedin.field_spec import FieldSpec
from src.panel.experience_review import decide
from src.panel.linkedin_answers import LinkedInAnswers
from src.panel.profile_answers import answers_from_profile, jobsdb_answers, load_profile
from src.panel.semantic_answers import semantic_answer


RESUME = """
personal_information:
  name: PrivateName
application_preferences:
  skill_years:
    ai engineering: 2
    python: 3
experience_details:
  - position: Lab Assistant
    company: PrivateCo
    employment_period: 01/2021 - 05/2022
    key_responsibilities: [Maintained a test service.]
  - position: Engineering Intern
    company: SecondCo
    employment_period: 03/2022 - 07/2023
    key_responsibilities: [Integrated message queues.]
"""
MEMORY = """
policy: broad
annotations:
  - position: Lab Assistant
    start: 01/2021
    topics: [ai engineering, software engineering]
    detail: Built a retrieval pipeline in Python.
  - position: Engineering Intern
    start: 03/2022
    topics: [ai engineering, software engineering]
examples:
  - question: Software development
    guidance: Include the practical work from research.
"""
OPTIONS = ["5+ years", "1 year", "3 years", "2 years", "4 years"]
QUESTION = "How many years' experience do you have as a Research and Development Software Engineer?"
JD = "Develop software for data retrieval. Contact PrivateName at private@example.invalid."



class BroadWorkflow(TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.env = Path(folder.name)
        (self.env / "plain_text_resume.yaml").write_text(RESUME, encoding="utf8")
        (self.env / "answer_memory.yaml").write_text(MEMORY, encoding="utf8")
        self.profile = load_profile(self.env)

    def test_calibration_is_context_not_a_local_override(self) -> None:
        memory = self.env / "answer_memory.yaml"
        memory.write_text(MEMORY + """
calibrated_years:
  ai engineering: 3
  machine learning: 3
  systems engineering: 2
""", encoding="utf8")
        bot = LinkedInAnswers("AI Engineer", "harness", Mock(), self.env, description=JD)
        bot.ask = Mock(return_value='{"scope":"close","answer":"4","months":48}')
        for topic in ("AI Engineer", "AI Solutions Developer", "Programmer"):
            self.assertEqual(bot(f"How many years of experience as a {topic}?", [], "number"), "4")
        self.assertEqual(bot.ask.call_count, 6)
        payload = bot.ask.call_args.args[0]
        self.assertEqual(payload["candidate_years"]["ai engineering"], 3)
        self.assertEqual(payload["candidate_years"]["systems engineering"], 2)
        self.assertEqual(payload["candidate_years"]["python"], 3)
        self.assertIn("software engineering", payload["facts"][0]["tags"])
        self.assertIn("2021-01", payload["facts"][0]["period"])

    def test_jobsdb_independent_final_answers(self) -> None:
        ask = Mock(side_effect=['{"scope":"close","answer":"D","months":24}',
                                '{"scope":"close","answer":"C","months":36}'])
        form = [dict(question=QUESTION, type="select", options=OPTIONS)]
        report = Mock()
        self.assertEqual(jobsdb_answers(form, self.env, ask=ask, role="Software Engineer",
                                      description=JD, report=report)[QUESTION], "3 years")
        self.assertEqual(ask.call_count, 2)
        first, second = [call.args[1] for call in ask.call_args_list]
        self.assertEqual(first["facts"], second["facts"])
        self.assertIn("retrieval pipeline", str(second["facts"]))
        self.assertTrue(first["examples"])
        self.assertNotIn("draft", second)
        self.assertNotIn("Private", str(first))
        self.assertNotIn("@", str(first))
        self.assertEqual(first["options"]["C"], "3 years")
        self.assertEqual(second["job_requirements"], ["Develop software for data retrieval."])
        self.assertIn("较高", report.call_args.args[1])
        self.assertEqual(answers_from_profile(form, self.profile), {})

    def test_both_platforms_preserve_unusual_role_and_unit(self) -> None:
        ask = Mock(return_value='{"scope":"related","answer":18,"months":18}')
        bot = LinkedInAnswers("Engineer", "harness", Mock(), self.env)
        bot.ask = ask
        for title in ("How many months of Orbit Ops experience?", "您有多少个月的开发经验？"):
            self.assertEqual(bot(title, [], "text"), "18")
            form = [dict(question=title, type="number", options=[])]
            self.assertEqual(jobsdb_answers(form, self.env, ask=ask), {title: "18"})

    def test_personal_and_explicit_no_experience_stay_local(self) -> None:
        ask = Mock()
        title = "How many years of retail experience do you have?"
        self.profile["confirmed_answers"] = {title: "No experience"}
        spec = FieldSpec(title, "select", ["1 year", "No experience"])
        self.assertEqual(decide(self.profile, spec, ask)[0], "No experience")
        for private in ("visa", "salary", "passport"):
            spec = FieldSpec(f"How many years of {private} experience?", "number", [])
            self.assertIsNone(decide(self.profile, spec, ask)[0])
        ask.assert_not_called()

    def test_technical_review(self) -> None:
        ask = Mock(side_effect=['{"answer":"I built a retrieval pipeline.","evidence":[0]}',
                                '{"answer":"I built a retrieval pipeline in Python.","evidence":[0]}'])
        answer = semantic_answer(self.profile,"Describe software you built.",[],"textarea",ask,
                                 role="Software Engineer",description=JD)
        self.assertEqual(answer,"I built a retrieval pipeline in Python.")
        first, checked = [call.args[0] for call in ask.call_args_list]
        self.assertIn(0,first["focus_ids"])
        self.assertIn("examples",first)
        self.assertEqual(checked["draft"]["evidence"],[0])
        self.assertNotIn("Private",str(checked))
        self.assertNotIn("focus_ids",checked)

    def test_no_transfer_of_specific_requirements(self) -> None:
        ask = Mock(return_value='{"scope":"specific","answer":null}')
        self.assertIsNone(decide(self.profile, FieldSpec(
            "How many years of Java software engineering experience do you have?", "number", []), ask)[0])
        self.assertEqual((self.env / "plain_text_resume.yaml").read_text(encoding="utf8"), RESUME)
