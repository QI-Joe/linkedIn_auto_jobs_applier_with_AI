"""读取 LinkedIn 的登录态搜索结果页。"""

import re

from selenium.common.exceptions import (
    ElementClickInterceptedException, ElementNotInteractableException,
    StaleElementReferenceException, TimeoutException,
)
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement

from src.utils.utils import scroll_slow
from src.utils.interaction import before_action


class ListingStructureError(Exception):
    """预期的职位列表结构缺失，调用方可据此区分空列表与解析失败。"""


def read_job_tiles(driver: WebDriver) -> list[WebElement]:
    """滚动已有结果区并读取卡片；不打开详情或申请弹窗。"""
    results = driver.find_elements(By.CLASS_NAME, "jobs-search-results-list")
    if not results:
        raise ListingStructureError("未找到 LinkedIn 搜索结果区 jobs-search-results-list")

    scroll_slow(driver, results[0])
    scroll_slow(driver, results[0], step=300, reverse=True)

    containers = driver.find_elements(By.CLASS_NAME, "scaffold-layout__list-container")
    if not containers:
        raise ListingStructureError("未找到 LinkedIn 卡片容器 scaffold-layout__list-container")
    return containers[0].find_elements(By.CLASS_NAME, "jobs-search-results__list-item")


class ApplicationsClosed(Exception):
    """当前职位已明确停止接收申请，不应排入技术重试。"""


def closed_header(text: str) -> bool:
    # 只读职位首屏独立提示，避免把正文或推荐列表的状态算在当前岗位上。
    for line in text.splitlines()[:30]:
        label = " ".join(line.casefold().split()).rstrip(".。")
        if label in {"about the job", "similar jobs", "more jobs", "关于职位", "關於職位", "相似职位", "類似職缺"}:
            break
        if label in {"not currently accepting applications", "no longer accepting applications",
                     "暂不接受申请", "暫不接受申請", "不再接受申请", "不再接受申請"}:
            return True
    return False


def application_entry(driver: WebDriver) -> WebElement | bool:
    try:
        main = driver.find_elements(By.CSS_SELECTOR, 'main, [role="main"]')
        visible = [node for node in main if node.is_displayed()]
        if len(visible) == 1 and closed_header(visible[0].text):
            raise ApplicationsClosed
        return easy_apply_button(driver)
    except StaleElementReferenceException:
        return False


# 下列选择器只面向当前职位及唯一可见的申请弹窗。
def easy_apply_button(driver: WebDriver) -> WebElement | bool:
    # 独立职位页会在首屏加载后替换按钮。让 WebDriverWait 重新定位，不重试点击。
    try:
        buttons = driver.find_elements(By.XPATH, '//button[normalize-space(.)="Easy Apply"]')
        visible = [b for b in buttons if b.is_displayed() and b.is_enabled()]
        return visible[0] if len(visible) == 1 else False
    except StaleElementReferenceException:
        return False


def dialog_step(driver: WebDriver) -> tuple[WebElement, str, WebElement] | bool:
    # 只在同一弹窗里找唯一的前进按钮。重绘时只重新定位，不重试点击。
    try:
        dialogs = driver.find_elements(By.CSS_SELECTOR, '[data-testid="dialog"], [role="dialog"]')
        visible = [d for d in dialogs if d.is_displayed()]
        if not visible:
            visible = [d for d in driver.find_elements(By.CSS_SELECTOR, ".jobs-easy-apply-content")
                       if d.is_displayed()]
        if len(visible) != 1:
            return False
        dialog = visible[0]
        forward = [b for b in dialog.find_elements(By.TAG_NAME, "button")
                   if b.is_displayed() and b.text.strip() in {"Next", "Review", "Submit application"}]
        if len(forward) != 1:
            return False
        return dialog, forward[0].text.strip(), forward[0]
    except StaleElementReferenceException:
        return False


def profile_section(dialog: WebElement) -> str:
    # 这两页常只有编辑按钮，没有 input。不能把只剩 Next 的加载框当作履历页。
    headings = dialog.text.splitlines()
    for name in ("Work experience", "Education"):
        if name in headings and any(
                b.is_displayed() and b.text.strip() == "Add " + name.lower()
                for b in dialog.find_elements(By.TAG_NAME, "button")):
            return name
    return ""


def step_key(dialog: WebElement, label: str) -> tuple[str, ...]:
    # 连续两步都可能叫 Next。只取结构和问题文本，不记录电话、邮箱和答案。
    parts = [label]
    for node in dialog.find_elements(By.CSS_SELECTOR, "h2,h3,legend,label,[role=heading],[role=progressbar]"):
        if node.is_displayed():
            parts.append(node.get_attribute("aria-valuenow") or node.get_attribute("aria-valuetext") or node.text.strip())
    # 两个连续的 Yes/No 题组常用同样的标签。题干可能只在组前的段落中。
    for group in dialog.find_elements(By.CSS_SELECTOR, 'fieldset,[role="radiogroup"],[role="group"]'):
        if not group.is_displayed():
            continue
        if group.get_attribute("aria-label") or group.get_attribute("aria-labelledby"):
            parts.append(group.accessible_name)
        for node in group.find_elements(By.XPATH, './preceding-sibling::*[1][self::p] | ./p[1]'):
            if node.is_displayed():
                parts.append(node.text.strip())
    controls = dialog.find_elements(By.CSS_SELECTOR, "input,select,textarea")
    if not controls and label in {"Next", "Review"}:
        parts.append(profile_section(dialog))
    for node in controls:
        parts.append(node.get_attribute("type") or node.tag_name)
        if node.get_attribute("aria-labelledby") or node.get_attribute("aria-label"):
            parts.append(node.accessible_name)
    return tuple(parts)


def changed_step(driver: WebDriver, previous: tuple[str, ...]) -> bool:
    try:
        step = dialog_step(driver)
        if step and invalid_message(step[0]):
            raise InvalidAnswer("Invalid input")
        if not step:
            return False
        dialog, label, _ = step
        # 页面切换有时先显示一个仅含 Next 的加载框，不能登记成真实的新步骤。
        if dialog.get_attribute("aria-busy") == "true" or any(
                item.is_displayed() for item in dialog.find_elements(By.CSS_SELECTOR, '[aria-busy="true"]')):
            return False
        if label != "Submit application" and not (resume_step(dialog) or dialog.find_elements(
                By.CSS_SELECTOR, 'input:not([type=hidden]),select,textarea') or profile_section(dialog)):
            return False
        return step_key(dialog, label) != previous
    except StaleElementReferenceException:
        return False


def resume_rows(dialog: WebElement) -> list[tuple[str, WebElement, WebElement]]:
    """每个文件只关联最近的独立单选卡片，避免在整组里误选相邻简历。"""
    rows = []
    for radio in dialog.find_elements(By.CSS_SELECTOR, 'input[type="radio"]'):
        containers = radio.find_elements(By.XPATH, './ancestor::*[.//p and count(.//input[@type="radio"])=1][1]')
        if not containers or not containers[0].is_displayed():
            continue
        row = containers[0]
        names = [p.text.strip() for p in row.find_elements(By.TAG_NAME, "p")
                 if p.text.strip().lower().endswith((".pdf", ".docx", ".doc"))]
        if len(names) == 1:
            rows.append((names[0], radio, row))
    return rows


class InvalidAnswer(ValueError):
    """平台返回字段校验错误，等待或继续点击不会修正答案。"""


def invalid_message(dialog: WebElement) -> bool:
    # LinkedIn 有些数字题渲染为普通文本框，点 Review 后才显示纯文本错误。
    if any(re.fullmatch(r"invalid input\.?", line.strip(), re.I) for line in dialog.text.splitlines()):
        return True
    # 常驻的 Numbers only 只是格式提示，仅在错误容器中作为校验失败。
    for alert in dialog.find_elements(By.CSS_SELECTOR, '[role=alert], [aria-live=assertive]'):
        if alert.is_displayed() and re.fullmatch(
                r"(?:(?:please )?enter (?:a )?(?:valid |whole )?(?:number|integer)|(?:numbers|digits) only)\.?",
                alert.text.strip(), re.I):
            return True
    # 表单框架也可把告警挂在弹窗旁边。只核对紧邻的可见告警，排除页面其他内容。
    alerts = dialog.find_elements(By.XPATH, './following-sibling::*[1][@role="alert"]')
    return any(node.is_displayed() and node.text.strip().casefold() == "invalid input" for node in alerts)


def needs_input(dialog: WebElement) -> bool:
    if invalid_message(dialog):
        return True
    controls = dialog.find_elements(By.CSS_SELECTOR, 'input:invalid, textarea:invalid, select:invalid, [aria-invalid="true"]')
    return any(c.is_displayed() and c.get_attribute("type") != "file" for c in controls)


def resume_step(dialog: WebElement) -> bool:
    return bool(dialog.find_elements(By.XPATH, './/button[normalize-space(.)="Upload resume"]')
                or dialog.find_elements(By.CSS_SELECTOR, 'input[type="file"]'))


def resume_input(dialog: WebElement) -> WebElement | None:
    fields = dialog.find_elements(By.CSS_SELECTOR, 'input[type="file"]')
    if len(fields) != 1 or not dialog.find_elements(By.XPATH, './/button[normalize-space(.)="Upload resume"]'):
        return None
    # 弹窗也可能只有求职信的文件框。要求控件自身明确标注 resume。
    field = fields[0]
    labels = " ".join(field.get_attribute(key) or "" for key in ("name", "id", "aria-label", "data-testid"))
    if "resume" not in labels.lower() or "cover" in labels.lower() or not field.is_enabled():
        return None
    return field


def skip_follow(dialog: WebElement, company: str) -> bool:
    """不附带关注公司。仅取消本次申请中明确的 Follow 选项。"""
    for control in dialog.find_elements(By.CSS_SELECTOR, 'input[type="checkbox"]'):
        if not control.is_selected():
            continue
        name = " ".join(control.accessible_name.split()).casefold()
        expected = " ".join(f"Follow {company} to stay up to date with their page".split()).casefold()
        if name != expected:
            return False
        from src.linkedin.questions import label_for
        if not control.is_enabled():
            return False
        before_action()
        if not control.is_selected():
            continue
        try:
            # 固定页脚可能挡住标签。原生复选框支持键盘切换，按键只发送给该控件。
            if control.is_displayed() or control.get_attribute("tabindex") == "0":
                control.send_keys(Keys.SPACE)
            else:
                target = label_for(dialog, control)
                if target is None or not target.is_displayed():
                    return False
                target.click()
        except (ElementClickInterceptedException, ElementNotInteractableException):
            return False
        if control.is_selected():
            return False
    return True


def _success_text(text: str) -> bool:
    # 新版可能用普通段落或多行富文本，匹配完整状态行，排除说明文字。
    cleaned = re.sub(r"[\u200b\u2060\ufeff]", "", text)
    return any(re.fullmatch(
        r"(?:your )?application (?:(?:was |has been )?(?:sent|submitted)(?: to .+)?|successfully submitted)[!.]?",
        " ".join(line.split()), re.IGNORECASE) for line in cleaned.splitlines())


def _receipt_dialogs(driver: WebDriver) -> list[WebElement]:
    roots = driver.find_elements(By.CSS_SELECTOR,
        'dialog, [role="dialog"], [role="alertdialog"], [data-testid="dialog"], [aria-modal="true"], .artdeco-modal')
    matches = [node for node in roots if node.is_displayed() and _success_text(node.text)]
    # 同一弹窗有多层容器时只保留内层，不在外层查其他弹窗的按钮。
    return [node for node in matches if not any(
        other != node and driver.execute_script("return arguments[0].contains(arguments[1])", node, other)
        for other in matches)]


def sent_notice(driver: WebDriver) -> bool:
    if _receipt_dialogs(driver):
        return True
    for node in driver.find_elements(By.CSS_SELECTOR, 'h2,h3,[role="heading"],[role="status"],[role="alert"]'):
        if node.is_displayed() and _success_text(node.text):
            return True
    # 独立职位页可能只更新顶部申请状态。上游在点击前后都校验职位 URL。
    for main in driver.find_elements(By.TAG_NAME, "main"):
        for line in main.text.splitlines()[:45]:
            label = line.strip().casefold()
            if label in {"about the job", "similar jobs", "more jobs"}:
                break
            if label == "application submitted":
                return True
    return False


def dismiss_receipt(driver: WebDriver) -> str:
    """历史库已确认成功。只关回执，不点推荐操作，不重试点击。"""
    # 职位状态有时先于弹窗更新，保留一次观察间隔。
    before_action()
    dialogs = _receipt_dialogs(driver)
    if not dialogs:
        return "未见需关闭的成功弹窗"
    if len(dialogs) != 1:
        return "成功弹窗不唯一，未点击"
    buttons = [b for b in dialogs[0].find_elements(By.TAG_NAME, "button")
               if b.is_displayed() and b.is_enabled()]
    for names in ({"dismiss", "close", "close dialog", "dismiss dialog"}, {"done"}, {"not now"}):
        matches = [b for b in buttons if b.accessible_name.strip().casefold() in names]
        if not matches:
            continue
        if len(matches) != 1:
            return "成功弹窗关闭按钮不唯一，未点击"
        matches[0].click()
        try:
            WebDriverWait(driver, 3, poll_frequency=0.2,
                          ignored_exceptions=(StaleElementReferenceException,)).until(
                lambda page: not _receipt_dialogs(page))
        except TimeoutException:
            return "未确认成功弹窗关闭，不重复点击"
        return "已关闭成功弹窗"
    return "未找到安全的关闭按钮，未点击"
