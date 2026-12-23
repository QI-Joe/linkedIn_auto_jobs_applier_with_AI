"""不访问真实页面。验证异步导航时不能串岗或把缩略内容传给模型。"""
from unittest import TestCase
from unittest.mock import Mock, patch

from checks.check_panel import job
from src.panel.browser import inspect_page, read_detail
from src.panel.search import address
from src.panel.config import Plan


class DetailTests(TestCase):
    def setUp(self) -> None:
        self.card = job("123")
        self.driver = Mock(current_url=self.card.link)
        self.driver.execute_script.side_effect = lambda code, *args: "document.readyState" in code
        self.driver.find_elements.return_value = []
        self.panel = Mock()
        self.panel.get_attribute.return_value = """
            <div data-automation="jobDetailsPage">
            <h1 data-automation="job-detail-title">AI Engineer</h1>
            <p data-automation="advertiser-name">Demo</p>
            <div data-automation="jobAdDetails">Example duties</div>
            <a data-automation="job-detail-apply" href="/job/123/apply">Quick Apply</a></div>"""
        self.panel.text = "AI Engineer"
        self.body = Mock(text="Build Python pipelines and maintain dashboards.")
        self.body.find_elements.return_value = []
        self.panel.find_elements.return_value = [self.body]
        panel = patch("src.panel.browser.detail_panel", return_value=self.panel)
        panel.start()
        self.addCleanup(panel.stop)

    def test_detail_identity_and_text(self) -> None:
        actual = read_detail(self.driver, self.card, self.card.link)
        self.assertEqual(actual.description, self.body.text)
        self.assertEqual(actual.get_platform_data("job_id"), "123")
        for key in ("title", "company"):
            with patch.object(self.card, key, "Another"):
                self.assertIsNone(read_detail(self.driver, self.card, self.card.link))
        self.driver.current_url = "https://hk.jobsdb.com/job/345"
        self.assertIsNone(read_detail(self.driver, self.card, self.card.link))

    def test_no_truncated_busy_or_hidden_description(self) -> None:
        for text in ("Loading...", "Maintain a search infrastructure and plan..."):
            with patch.object(self.body, "text", text):
                self.assertIsNone(read_detail(self.driver, self.card, self.card.link))
        self.body.is_displayed.return_value = False
        self.assertIsNone(read_detail(self.driver, self.card, self.card.link))
        self.body.is_displayed.return_value = True
        self.body.find_elements.return_value = [Mock()]
        self.assertIsNone(read_detail(self.driver, self.card, self.card.link))

    def test_do_not_drop_canonical_when_scoping_visible_panel(self) -> None:
        canonical = Mock()
        canonical.get_attribute.return_value = "https://hk.jobsdb.com/job/345"
        self.driver.find_elements.return_value = [canonical]
        with self.assertRaisesRegex(ValueError, "职位 ID"):
            read_detail(self.driver, self.card, self.card.link)

    def test_wrong_jobsdb_keyword_and_offset(self) -> None:
        plan = Plan.parse(dict(platform="jobsdb", keywords=["AI"], hours=168, target=1))
        expected = address(plan, "AI", 1)
        self.driver.title = "Search"
        self.driver.execute_script.side_effect = None
        self.driver.execute_script.return_value = "Jobs"
        for page in (address(plan, "Developer", 1), address(plan, "AI", 2)):
            self.driver.current_url = page
            self.assertIsNone(inspect_page(self.driver, "jobsdb", expected))
        self.driver.current_url = expected
        self.assertEqual(inspect_page(self.driver, "jobsdb", expected), "jobs")
