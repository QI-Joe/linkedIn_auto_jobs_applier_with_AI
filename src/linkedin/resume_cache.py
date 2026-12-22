"""只在领英本页核验已存简历。文件内容和下载地址均不写入日志或磁盘。"""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from src.linkedin.scraper import resume_rows
from src.utils.interaction import before_action
from src.preparation.attachments import resume_name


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
    for name, radio, row in candidates:
        if not radio.is_enabled() or remote_digest(driver, row) != checksum:
            continue
        if not radio.is_selected():
            labels = [el for el in row.find_elements(By.TAG_NAME, "label")
                      if el.get_attribute("for") == radio.get_attribute("id") and el.is_displayed()]
            before_action()
            if len(labels) == 1:
                labels[0].click()
            elif radio.is_displayed():
                radio.click()
            else:
                continue

        def selected(_: WebDriver) -> bool:
            active = [r for _, r, _ in resume_rows(dialog) if r.is_selected()]
            return active == [radio]
        WebDriverWait(driver, 6).until(selected)
        return name
    return ""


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
