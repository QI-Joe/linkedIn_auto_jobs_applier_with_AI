"""脱敏的本地资料、跨关键词时效与版本检查，不连接外部网站。"""
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
from threading import Event, Thread
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from lxml import html
from src.linkedin.snapshot import read_jobs
from src.panel import pipeline, launcher, search
from src.panel.config import Plan
from src.panel.linkedin_answers import LinkedInAnswers
from src.panel.runner import Task, Engine
from checks.check_panel import job, passing_screen, PLAN


class ProfileTests(TestCase):
    def setUp(self) -> None:
        self.resolver = LinkedInAnswers("Engineer", "deepseek", Mock(), Path("unused"))
        self.resolver.client = Mock()
        self.resolver.profile = {
            "VisaInHK": {"authorized_now": True, "future_sponsorship": True},
            "languages": [{"language": "Cantonese", "proficiency": "Fundamental"},
                          {"language": "Mandarin", "proficiency": "Native"},
                          {"language": "Japanese", "proficiency": "Intermediate"}],
            "DevelopRole": {"software_engineer": "3 years"}}

    def test_work_and_sponsorship_are_separate(self) -> None:
        for prompt, answer in [
            ("Are you legally authorized to work in Hong Kong SAR?", "Yes"),
            ("Are you legally authorised to work in Canada?", None),
            ("Will you now or in the future require sponsorship for employment visa status?", "Yes"),
            ("Will you require employer sponsorship for a work visa or work permit in Hong Kong?", "Yes"),
            ("Will you require visa sponsorship in the US?", None),
            ("Do you currently require visa sponsorship?", None),
            ("Can you work without sponsorship indefinitely?", None),
            ("Are you fluent in Cantonese? (Native / Professional level)", "No")]:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.resolver(prompt, ["Yes", "No"], "radio"), answer)
        self.resolver.client.invoke.assert_not_called()

    def test_languages_and_exact_role(self) -> None:
        self.assertEqual(self.resolver("What is your level of proficiency in Japanese?",
                                       ["Intermediate", "Professional"], "select"), "Intermediate")
        self.assertEqual(self.resolver("What is your level of proficiency in Chinese?",
                                       ["None", "Professional", "Native or bilingual"], "select"), "Native or bilingual")
        self.assertEqual(self.resolver("What language(s) can you speak at a native or business level?",
                                       ["Mandarin", "Japanese", "Cantonese"], "checkbox"), ["Mandarin"])
        self.assertIsNone(self.resolver("What is your level of proficiency in Japanese?",
                                        ["None", "Professional"], "select"))
        self.resolver.ask = Mock(return_value='{"scope":"close","answer":"3"}')
        self.assertEqual(self.resolver("How many years of work experience do you have with Software Engineering?",
                                       [], "text"), "3")
        self.resolver.client.invoke.assert_not_called()


    def test_user_confirmed_fields_and_completed_degree(self) -> None:
        self.resolver.preferences = {
            "skill_years": {"agent development": 4, "python": 5},
            "language_levels": {"english": "Professional"}}
        self.resolver.profile["education_details"] = [
            {"education_level": "Bachelor of Science", "year_of_completion": 2020},
            {"education_level": "Master of Science", "year_of_completion": 2099}]
        ask = "How many years of work experience do you have with {}?"
        for topic, answer in [("Python (Programming Language)", "5"), ("Python", "5"),
                              ("Agent Development", "4"), ("Agent Development in finance", None),
                              ("Python and SQL", None)]:
            self.resolver.ask = Mock(return_value=json.dumps(dict(scope="specific", answer=answer)))
            self.assertEqual(self.resolver(ask.format(topic), [], "text"), answer)
            self.assertEqual(self.resolver.ask.call_count, 2)
        level = "What is your level of proficiency in English?"
        self.assertEqual(self.resolver(level, ["Conversational", "Professional"], "select"), "Professional")
        self.assertIsNone(self.resolver(level, ["Conversational", "Native or bilingual"], "select"))
        degree = "Have you completed the following level of education: {}?"
        for name, answer in [("Bachelor's Degree", "Yes"), ("Bachelor’s Degree", "Yes"),
                             ("Master's Degree", None), ("Bachelor's Degree in Finance", None)]:
            self.assertEqual(self.resolver(degree.format(name), ["Yes", "No"], "radio"), answer)
        self.resolver.client.invoke.assert_not_called()

    def test_residence_and_bounded_levels(self) -> None:
        from src.linkedin.questions import Question
        self.resolver.profile.update(country="Hong Kong", fluent=["English", "Mandarin"])
        self.assertEqual(self.resolver("Where do you currently live?", ["Hong Kong SAR", "Other"], "select"),
                         "Hong Kong SAR")
        self.assertEqual(self.resolver("What language(s) can you speak at a native or business level?",
                                       ["English", "Japanese", "Chinese"], "checkbox"), ["English", "Chinese"])
        prompt = ("Will you require employer sponsorship for a work visa or work permit in the "
                  "country where you currently reside or are currently based?")
        self.assertEqual(self.resolver(prompt, ["Yes", "No"], "radio"), "Yes")
        self.resolver.profile["country"] = "Other"
        self.assertIsNone(self.resolver(prompt, ["Yes", "No"], "radio"))
        q = Question("Select up to 3 programming languages", "checkbox", Mock(),
                     ["Java Beginner", "Java Advanced", "Python Intermediate"], [])
        self.assertFalse(q.valid(["Java Beginner", "Java Advanced"]))
        self.assertTrue(q.valid(["Python Intermediate", "Java Beginner"]))
        self.resolver.client.invoke.assert_not_called()

    def test_model_failures_and_private_facts(self) -> None:
        from src.panel.linkedin_answers import facts
        raw = {"experience_details": [{"key_responsibilities": [
            {"a": "Built a service."}, {"b": "My salary is 999"}, {"c": "Call 1111111"}]}]}
        with patch("src.panel.linkedin_answers.read_mapping", return_value=raw):
            self.assertEqual(facts(), ["Built a service."])
            self.resolver.profile = raw
            self.resolver.client.invoke.side_effect = RuntimeError("private payload")
            self.assertIsNone(self.resolver("Describe a software project", [], "text"))
            self.assertNotIn("private payload", str(self.resolver.report.call_args_list))
        self.resolver.preferences = {"employed": True, "currency": "HKD", "current_monthly_salary": 999}
        self.assertEqual(self.resolver("Are you currently employed?", ["Yes", "No"], "radio"), "Yes")
        self.assertEqual(self.resolver("Current monthly salary?", [], "text"), "999")
        self.assertEqual(self.resolver.client.invoke.call_count, 3)

    def test_job_cache_confirmation_freshness(self) -> None:
        from src.linkedin.questions import load_answers
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "12.json"
            prompt = "Tools?"
            for days, choices, expected in [(0, ["SQL", "Git"], ["Git"]), (40, ["SQL", "Git"], None),
                                            (0, ["Git", "Other"], None)]:
                stamp = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
                data = {"platform": "linkedin", "job_id": "12", "answers": {prompt: ["Git"]},
                        "metadata": {prompt: {"kind": "checkbox", "options": choices,
                                               "confirmed_at": stamp, "source": "user"}}}
                path.write_text(json.dumps(data), encoding="utf8")
                cache = load_answers(path, "12")
                self.assertEqual(cache.lookup(prompt, "checkbox", ["Git", "SQL"]), expected)
                self.assertIsNone(cache.lookup(prompt, "radio", ["Git", "SQL"]))
            data["answers"] = {"Current monthly salary?": "123"}
            data.pop("metadata")
            path.write_text(json.dumps(data), encoding="utf8")
            cache = load_answers(path, "12")
            self.assertIsNone(cache.lookup("Current monthly salary?", "text", []))


class SearchTests(TestCase):
    def setUp(self) -> None:
        self.plan = Plan.parse(dict(PLAN, platform="linkedin", hours=1, submit=False))

    def test_verified_detail_time(self) -> None:
        markup = """<main><section componentkey="SearchResultsMainContent">
        <div role="button" componentkey="job-card-component-ref-12"><p>Viewed</p></div></section>
        <div><a href="/jobs/view/12/">Engineer</a><p>Hong Kong · 18 minutes ago · 8 applicants</p></div>
        <div><header><h2>About the job</h2></header>
        <div data-testid="expandable-text-box">Published 2 minutes ago</div></div></main>"""
        for post, expected in [("18 minutes ago", "18 minutes ago"), ("Viewed", ""),
                               ("Reposted 2 days ago", "2 days ago")]:
            root = html.fromstring(markup.replace("18 minutes ago", post))
            self.assertEqual(read_jobs(root, "12")[0].get_platform_data("detail_time", ""), expected)
            self.assertFalse(read_jobs(root, "13")[0].get_platform_data("detail_time"))

    def test_scoped_query(self) -> None:
        url = search.address(self.plan, "AI + C++", 2)
        self.assertIn("f_TPR=r86400", url)
        self.assertTrue(search.same_search(url, url + "&currentJobId=12"))
        normalized = url.replace("&location=Hong+Kong", "")
        self.assertTrue(search.same_search(url, normalized))
        self.assertFalse(search.same_search(url, url.replace("Hong+Kong", "Singapore")))
        for new in (url.replace("AI", "ML"), url.replace("25", "0"), url.replace("86400", "604800")):
            self.assertFalse(search.same_search(url, new))

    def test_viewed_retry_once_and_stale(self) -> None:
        for age, scored in [("2 hours ago", 0), ("12 minutes ago", 1)]:
            task = Task(self.plan, pipeline.cycle)
            card = job("123")
            card.platform, card.apply_method = "linkedin", "Easy Apply"
            card.link = "https://www.linkedin.com/jobs/view/123/"
            card.date_posted = "Viewed"
            db, screen = Mock(), passing_screen()
            db.get.return_value = None
            with patch.object(pipeline.browser, "detail", return_value=card) as detail:
                for key in ["AI", "ML", "other"]:
                    task.keyword = key
                    if key == "ML":
                        card.set_platform_data("detail_time", age)
                    pipeline.process(task, Mock(), db, screen, 1, card, datetime.now(timezone.utc))
                self.assertEqual(detail.call_count, 2)
                self.assertEqual(screen.evaluate.call_count, scored)
                self.assertEqual(task.counts["scanned"], 1)
                self.assertEqual(task.counts["skipped"], 1-scored)
                self.assertFalse(task.followups)

    def test_single_use_approval(self) -> None:
        engine = Engine(Mock())
        task = engine.task = Task(self.plan, engine.cycle)
        ready = Event()
        results = []
        def request() -> None:
            results.append(task.confirm_submission(job("123"), "Software", ready.set))
        worker = Thread(target=request, daemon=True)
        worker.start()
        self.assertTrue(ready.wait(2))
        pending = engine.status()["approval"]
        data = {"id": task.id, "token": pending["token"], "approve": True}
        with self.assertRaises(ValueError):
            engine.command("decide", dict(data, token="old"))
        engine.command("decide", data)
        worker.join(2)
        self.assertEqual(results, [True])
        self.assertIsNone(engine.status()["approval"])
        with self.assertRaises(ValueError):
            engine.command("decide", data)

    def test_timeout_cannot_approve(self) -> None:
        task = Task(self.plan, pipeline.cycle)
        with patch("src.panel.runner.monotonic", side_effect=[0, 301]):
            self.assertFalse(task.confirm_submission(job("123"), "AI", Mock()))
        self.assertIsNone(task.approval)

    def test_unverified_goes_to_followup_once(self) -> None:
        task = Task(self.plan, pipeline.cycle)
        card = job("77")
        card.platform = "linkedin"
        task.unverified["77"] = (card, "ML", "missing time")
        task.finish_unverified()
        task.finish_unverified()
        self.assertEqual(task.counts["skipped"], 1)
        self.assertEqual(task.snapshot()["followups"][0]["job_id"], "77")

    def test_old_service_is_detected(self) -> None:
        with patch.object(launcher, "request", side_effect=[{"hours": {"linkedin": [], "jobsdb": []},
                          "models": {"deepseek": 1}}, {"state": "running"}]):
            self.assertTrue(launcher.status()["outdated"])
