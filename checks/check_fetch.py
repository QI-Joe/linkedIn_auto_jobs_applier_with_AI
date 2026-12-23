"""不访问真实页面。验证异步导航时不能串岗或把缩略内容传给模型。"""
from collections.abc import Callable
from unittest import TestCase
from unittest.mock import Mock, patch

from checks.check_panel import job
from selenium.common.exceptions import TimeoutException

from checks.panel_smoke import LIST
from src.panel.browser import Listing, inspect_page, listing, read_detail
from src.panel.runner import Pause, Task
from src.panel.search import address, same_search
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


class JobsDBListingTests(TestCase):
    def setUp(self) -> None:
        plan = Plan.parse(dict(platform="jobsdb", keywords=["AI engineering"], hours=336, target=1))
        self.task = Task(plan, lambda _: None)
        self.task.keyword = plan.keywords[0]
        self.first = address(plan, self.task.keyword, 1)
        self.normalized = "https://hk.jobsdb.com/ai-engineering-jobs?daterange=14"
        self.driver = Mock(current_url=self.normalized, title="AI Engineering Jobs", page_source=LIST)
        self.driver.execute_script.side_effect = lambda script: True if "readyState" in script else "Jobs"

    def test_jobsdb_omits_default_page_only(self) -> None:
        self.assertTrue(same_search(self.first, self.normalized))
        self.assertTrue(same_search(self.first, self.normalized + "&jobId=123"))
        second = address(self.task.plan, self.task.keyword, 2)
        self.assertFalse(same_search(second, self.normalized))
        self.assertTrue(same_search(second, self.normalized + "&page=2"))
        for actual in (self.normalized + "&page=", self.normalized + "&page=0",
                       self.normalized + "&page=1&page=2", second, self.normalized.split("?")[0],
                       self.normalized.replace("14", "7"), self.normalized.replace("ai-", "ml-")):
            self.assertFalse(same_search(self.first, actual), actual)

    def test_normalized_first_page_reaches_card_parser(self) -> None:
        # 将等候限制为两次真实解析。首页 URL 缺 page 时仍须连续读到相同卡片。
        def two_polls(ready: Callable[[Mock], Listing | None]) -> Listing | None:
            self.assertIsNone(ready(self.driver))
            return ready(self.driver)

        with patch("src.panel.browser.WebDriverWait") as wait:
            wait.return_value.until.side_effect = two_polls
            result = listing(self.driver, self.task, 1)
        self.assertIsNotNone(result)
        self.assertEqual([card.get_platform_data("job_id") for card in result.cards], ["123"])
        self.driver.get.assert_called_once_with(self.first)

    def test_timeout_explains_location_or_missing_cards(self) -> None:
        def expire(ready: Callable[[Mock], Listing | None]) -> None:
            self.assertIsNone(ready(self.driver))
            raise TimeoutException()

        with patch("src.panel.browser.WebDriverWait") as wait:
            wait.return_value.until.side_effect = expire
            with self.assertRaisesRegex(Pause, "第 2 页.*地址"):
                listing(self.driver, self.task, 2)
            self.driver.page_source = "<main>Unknown layout</main>"
            with self.assertRaisesRegex(Pause, "第 1 页.*卡片"):
                listing(self.driver, self.task, 1)
