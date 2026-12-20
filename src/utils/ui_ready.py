"""等页面完成校验。轮询只读，不在等待条件中点击或提交。"""
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait


def action_ready(driver: WebDriver, button: WebElement, label: str) -> bool:
    """只等待原控件启用。按钮被替换或变为另一种动作时交给人工核对。"""
    def ready(_: WebDriver) -> bool:
        if button.text.replace("\u2060", "").strip().casefold() != label.casefold():
            raise ValueError("步骤按钮已变化")
        return (button.is_displayed() and button.is_enabled()
                and button.get_attribute("aria-disabled") != "true"
                and button.get_attribute("aria-busy") != "true")

    try:
        return bool(WebDriverWait(driver, 5).until(ready))
    except (StaleElementReferenceException, TimeoutException, ValueError):
        return False
