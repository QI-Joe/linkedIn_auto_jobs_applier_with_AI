"""只允许展开职位正文。不得点击其他操作或跨职位使用旧控件。"""
from collections.abc import Callable
from unittest import TestCase
from unittest.mock import Mock, patch

from selenium.common.exceptions import StaleElementReferenceException

from src.panel.browser import detail, expand_linkedin


class ExpandTests(TestCase):
    @patch("src.panel.browser.before_action")
    @patch("src.panel.browser.folded_description", return_value=True)
    @patch("src.panel.browser.inspect_page")
    def test_only_current_more_button(self, inspect: Mock, folded: Mock, action: Mock) -> None:
        url = "https://www.linkedin.com/jobs/search-results/?currentJobId=123"
        driver = Mock(current_url=url)
        node, button = Mock(), Mock()
        driver.find_elements.return_value = [node]
        node.find_elements.return_value = [button]
        button.text = "… more"
        button.get_attribute.return_value = None
        expand_linkedin(driver, url)
        button.click.assert_called_once()
        button.text = "Easy Apply"
        expand_linkedin(driver, url)
        button.text = "… more"
        node.find_elements.return_value = [button, Mock()]
        expand_linkedin(driver, url)
        node.find_elements.return_value = [button]
        action.side_effect = lambda: setattr(driver, "current_url", url + "4")
        expand_linkedin(driver, url)
        button.click.assert_called_once()

    @patch("src.panel.browser.before_action")
    @patch("src.panel.browser.folded_description", return_value=True)
    @patch("src.panel.browser.inspect_page")
    @patch("src.panel.browser.read_detail")
    def test_replaced_body_and_delayed_button(self, read: Mock, inspect: Mock, folded: Mock, action: Mock) -> None:
        # 首屏正文被前端替换，第二屏还没有控件，第三次才可以展开。
        from checks.check_panel import job
        from src.panel.config import Plan
        from src.panel.search import address

        card = job("123")
        card.platform = "linkedin"
        plan = Plan.parse(dict(platform="linkedin", keywords=["AI"], hours=168, target=1))
        task = Mock(plan=plan, keyword="AI")
        driver = Mock(current_url=address(plan, "AI", 1, "123"))
        old, current, more = Mock(), Mock(), Mock()
        old.find_elements.side_effect = StaleElementReferenceException()
        more.text = "… more"
        more.get_attribute.return_value = None
        current.find_elements.side_effect = [[], [more], [more]]
        driver.find_elements.side_effect = [[old], [current], [current], [current]]
        # 点击后页面仍有一次未更新的折叠态，在等待全文时不能再次点击。
        results = iter([None, card, card, card])
        def read_after_click(*args: object) -> object:
            return next(results) if more.click.called else None
        read.side_effect = read_after_click
        with patch("src.panel.browser.WebDriverWait") as wait:
            def poll(condition: Callable[[Mock], object]) -> object:
                for _ in range(9):
                    result = condition(driver)
                    if result:
                        return result
                self.fail("未能取得重绘后的完整职位")
            wait.return_value.until.side_effect = poll
            self.assertIs(detail(driver, task, 1, card), card)
        driver.execute_script.assert_called_once_with(
            "arguments[0].scrollIntoView({block:'center', inline:'nearest', behavior:'instant'})", more)
        more.click.assert_called_once()
        driver.get.assert_called_once()
