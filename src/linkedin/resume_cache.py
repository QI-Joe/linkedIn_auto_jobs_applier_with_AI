"""只在领英本页核验已存简历。文件内容和下载地址均不写入日志或磁盘。"""
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from src.linkedin.scraper import resume_rows
from src.utils.interaction import before_action
from src.preparation.attachments import CacheConflict, UploadRecord, resume_name
from src.preparation.materials import digest


def remote_digest(driver: WebDriver, row: WebElement) -> str:
    # 浏览器读取当前卡片的站内 Download 链接，禁止跨域跳转。仅返回摘要。
    links = row.find_elements(By.CSS_SELECTOR, 'a[href]')
    if len(links) != 1:
        return ""
    return driver.execute_async_script("""
        const link = new URL(arguments[0].href), done = arguments[1];
        if (link.origin !== 'https://www.linkedin.com' || link.origin !== location.origin ||
            !link.pathname.startsWith('/ambry/')) return done('');
        (async () => {
            const res = await fetch(link, {mode:'same-origin', redirect:'error',
                cache:'no-store', signal:AbortSignal.timeout(8000)});
            if (!res.ok || Number(res.headers.get('Content-Length')) > 10000000) return '';
            const bytes = await res.arrayBuffer();
            const sha = await crypto.subtle.digest('SHA-256', bytes);
            return Array.from(new Uint8Array(sha), n=>n.toString(16).padStart(2,'0')).join('');
        })().then(done, () => done(''));
    """, links[0])


def select_saved(driver: WebDriver, dialog: WebElement, source: Path, checksum: str) -> str:
    rows = resume_rows(dialog)
    if not rows:
        return ""
    # 仅复用对外文件名规范且站内内容摘要相同的版本。
    candidates = [item for item in rows if item[0] == resume_name(source)]
    uncertain = False
    for name, radio, row in candidates:
        actual = remote_digest(driver, row)
        if not actual:
            uncertain = True
            continue
        if actual != checksum:
            continue
        if not radio.is_enabled():
            uncertain = True
            continue
        switching = not radio.is_selected()
        if switching:
            labels = [el for el in row.find_elements(By.TAG_NAME, "label")
                      if el.get_attribute("for") == radio.get_attribute("id") and el.is_displayed()]
            before_action()
            if len(labels) == 1:
                labels[0].click()
            elif radio.is_displayed():
                radio.click()
            else:
                uncertain = True
                continue

        def selected(current: WebDriver) -> bool:
            # 切换简历会重建单选框。多份同名 PDF 只能用当前选中卡片的内容区分。
            active = [item for item in resume_rows(dialog) if item[1].is_selected()]
            if len(active) != 1 or active[0][0] != name:
                return False
            _, chosen, card = active[0]
            if not chosen.is_enabled():
                return False
            if not switching and chosen == radio and card == row:
                return True
            return remote_digest(current, card) == checksum and chosen.is_selected()

        WebDriverWait(driver, 8, ignored_exceptions=(StaleElementReferenceException,)).until(selected)
        return name
    if uncertain:
        raise CacheConflict("同名简历无法核实或选中，未重复上传")
    return ""


class ResumeSaveTimeout(TimeoutException):
    """只携带可安全显示在工作台中的上传阶段提示。"""


SETTINGS = "https://www.linkedin.com/jobs/application-settings/"


def _stored_files(driver: WebDriver) -> Counter[str]:
    if driver.current_url != SETTINGS:
        raise CacheConflict("无法核实 LinkedIn 求职设置地址")
    if driver.find_elements(By.CSS_SELECTOR, 'button[aria-label="Show more resumes"]'):
        raise CacheConflict("求职设置还有折叠简历，未追加上传")
    prefix = "Show options for "
    buttons = driver.find_elements(By.XPATH, "//button[.//*[starts-with(normalize-space(.),'Show options for ')]]")
    return Counter(b.text.removeprefix(prefix) for b in buttons if b.is_displayed() and b.text.startswith(prefix))


def _settings_upload(driver: WebDriver) -> WebElement | bool:
    # 真实设置页使用 label[role=button]，文件框本身可隐藏。只操作唯一的 PDF 文件框。
    triggers = driver.find_elements(By.CSS_SELECTOR, 'button,label,[role="button"]')
    visible = [node for node in triggers if node.is_displayed() and node.text.strip() == "Upload resume"]
    if len(visible) != 1:
        return False
    fields = driver.find_elements(By.CSS_SELECTOR, 'input[type="file"]')
    if len(fields) != 1 or not fields[0].is_enabled():
        return False
    field = fields[0]
    accepted = {part.strip().lower() for part in (field.get_attribute("accept") or "").split(",")}
    if not accepted.intersection({"application/pdf", ".pdf"}):
        return False
    if visible[0].tag_name == "label" and visible[0].get_attribute("for"):
        if visible[0].get_attribute("for") != field.get_attribute("id"):
            return False
    return field


def save_for_reuse(driver: WebDriver, staged: Path, checksum: str, before: Counter[str],
                   record: UploadRecord, guard: Callable[[], None] | None) -> None:
    """申请弹窗里的临时上传可能随退出消失。先存到设置页，再回原岗位按内容核验。"""
    if sum(before.values()) >= 3 or staged.name != "Resume.pdf":
        raise CacheConflict("仅允许按需保存三份英文 PDF")
    driver.get(SETTINGS)
    wait = WebDriverWait(driver, 15, ignored_exceptions=(StaleElementReferenceException,))
    try:
        wait.until(_settings_upload)
        wait.until(lambda d: _stored_files(d) == before)
    except TimeoutException as exc:
        raise ResumeSaveTimeout("未定位唯一的 PDF 上传入口或简历列表未同步，尚未上传") from exc
    before_action()
    if guard:
        guard()
    field = _settings_upload(driver)
    if not field or _stored_files(driver) != before or digest(staged) != checksum:
        raise CacheConflict("求职设置或本地文件已变化，未上传")
    record.reserve()
    field.send_keys(str(staged.resolve()))
    expected = before + Counter([staged.name])
    try:
        wait.until(lambda d: _stored_files(d) == expected)
        driver.refresh()
        wait.until(lambda d: _stored_files(d) == expected)
    except TimeoutException as exc:
        raise ResumeSaveTimeout("已尝试上传，未确认刷新后新增一份，重试时仅核对缓存") from exc


def upload_notice(driver: WebDriver) -> bool:
    notices = driver.find_elements(By.CSS_SELECTOR, '[role="alert"],[role="status"]')
    return any(node.is_displayed() and node.text.strip().rstrip(".!") == "Resume uploaded successfully"
               for node in notices)


def existing_links(rows: list[tuple[str, WebElement, WebElement]], name: str) -> frozenset[str]:
    # 只在本次弹窗内比较同名旧卡片的链接，不写入日志或磁盘。
    links = set()
    for filename, _, row in rows:
        if filename != name:
            continue
        anchors = row.find_elements(By.CSS_SELECTOR, "a[href]")
        if len(anchors) == 1 and (url := anchors[0].get_attribute("href")):
            links.add(url)
    return frozenset(links)


@dataclass
class FreshUpload:
    """只在一次 send_keys 前后使用，不能作为下次复用简历的凭据。"""
    name: str
    before: Counter[str]
    previous_notice: bool
    old_links: frozenset[str] = frozenset()
    notified: bool = False
    reason: str = "未看到上传后的简历卡片"

    def observe(self, driver: WebDriver) -> None:
        # 通知可能在卡片或按钮重新渲染之前就消失。
        current = upload_notice(driver)
        if current and not self.previous_notice:
            self.notified = True
        self.previous_notice = current

    def matches(self, driver: WebDriver, dialog: WebElement, checksum: str) -> bool:
        rows = resume_rows(dialog)
        selected = [item for item in rows if item[1].is_selected()]
        if len(selected) != 1 or selected[0][0] != self.name or not selected[0][1].is_enabled():
            self.reason = "未唯一选中新上传的简历"
            return False
        row = selected[0][2]
        if row.find_elements(By.CSS_SELECTOR, "a[href]"):
            self.reason = "新卡片的文件内容与本地版本不符或下载无法核验"
            return remote_digest(driver, row) == checksum
        # 没有下载链接时，同名旧卡片不能凭文件名放行。
        if (Counter(name for name, _, _ in rows) != self.before + Counter([self.name])
                or len(self.old_links) != self.before[self.name]
                or existing_links(rows, self.name) != self.old_links):
            self.reason = "未能区分新增简历与已有卡片"
            return False
        self.reason = "缺少本次上传成功提示"
        return self.notified
