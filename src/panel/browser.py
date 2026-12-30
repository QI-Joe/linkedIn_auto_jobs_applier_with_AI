"""面板按任务选择专用 Chrome 的显示模式。拒绝访问、登录失效或结构变化时停止轮询。"""
from dataclasses import dataclass
import re
import subprocess
from urllib.parse import urlsplit

from lxml import html
from selenium import webdriver
from selenium.common.exceptions import ElementClickInterceptedException, StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from inspect_job_snapshot import parse_listing
from src.jobsdb.preparation import parse_detail
from src.jobsdb.scraper import already_applied, detail_panel
from src.panel.runner import Pause, Task
from src.panel.search import address, same_search
from src.utils.job import Job
from src.utils.interaction import before_action


def open_browser(*, headless: bool) -> WebDriver:
    from src.live_cli import _resolve_chrome_service, chromeBrowserOptions
    options = chromeBrowserOptions(headless=headless)
    if ("--headless=new" in options.arguments) != headless:
        raise Pause("浏览器模式与任务配置不一致，已停止启动")
    service = _resolve_chrome_service()
    # Windows 的 chromedriver 是控制台程序，独立后台启动时也不允许弹出命令窗口。
    service.creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return webdriver.Chrome(service=service, options=options)


def inspect_page(driver: WebDriver, site: str, search: str = "") -> str | None:
    page = urlsplit(driver.current_url)
    host = "hk.jobsdb.com" if site == "jobsdb" else "www.linkedin.com"
    text = driver.execute_script("return document.body?.innerText.slice(0,1500) || ''")
    banner = (driver.title + " " + text).casefold()
    if any(s in banner for s in ("you have been blocked", "attention required!", "just a moment...",
                                 "verify you are human", "security verification", "access denied",
                                 "you are unable to access", "captcha", "安全验证")):
        reason = "Cloudflare" if "cloudflare" in banner else "平台验证"
        raise Pause(f"{host} 拦截访问（{reason}），已暂停自动重试。请检查站点访问权限。")
    if any(p in page.path for p in ("/login", "/authwall", "/checkpoint", "/sign-in", "/signin")):
        raise Pause("专用浏览器登录失效或需要验证，请检查账号后再恢复")
    if (page.scheme, page.netloc) != ("https", host):
        raise Pause("已离开目标平台，请检查登录状态")
    if search and not same_search(search, driver.current_url):
        return None
    return text.casefold()


@dataclass(frozen=True)
class Listing:
    cards: list[Job]
    last: bool = False


def last_page(markup: str) -> bool:
    """只采信明确的末页信号。没有分页控件时由调用方检查下一页是否为空或重复。"""
    root = html.fragment_fromstring(markup, create_parent="div", parser=html.HTMLParser(no_network=True))
    nodes = root.xpath('.//a[@rel="next" or starts-with(@data-automation,"page-")]'
                       '|.//button[@aria-label or @data-testid]'
                       '|.//*[@role="navigation" or self::nav]//*[self::a or self::button]')
    forward = []
    for node in nodes:
        label = (node.get("aria-label") or node.get("title") or node.text_content()).strip().casefold()
        if ("next" in node.get("rel", "").split() or label in {"next", "next page", "下一页", "下一頁"}
                or node.get("data-testid") == "pagination-next"):
            forward.append(node)
    if forward:
        return all("disabled" in item.attrib or item.get("aria-disabled") == "true" for item in forward)
    # JobsDB 末页可能直接省略 Next，仅保留有当前页标记的数字页码。
    for nav in root.xpath('.//nav|.//*[@role="navigation"]'):
        current = nav.xpath('.//*[@aria-current="page"]')
        if len(current) != 1:
            continue
        numbers = [el.text_content().strip() for el in nav.xpath(".//a|.//button")]
        pages = [int(n) for n in numbers if n.isdecimal() and len(n) < 7]
        number = current[0].text_content().strip()
        if pages and number.isdecimal() and len(number) < 7 and int(number) > 1:
            return max(pages) <= int(number)
    return False


def listing(driver: WebDriver, task: Task, page: int) -> Listing:
    site = task.plan.platform
    target = address(task.plan, task.keyword, page)
    before_action()
    driver.get(target)
    previous = None
    waiting_for = "页面尚未加载完成"

    def ready(browser: WebDriver) -> Listing | None:
        nonlocal previous, waiting_for
        task.check()
        text = inspect_page(browser, site, target)
        if text is None:
            waiting_for = "搜索地址与任务不符，请核对关键词、日期范围和页码"
            previous = None
            return None
        # 旧 DOM 或加载中的空占位不能被当成末页。等待卡片身份和申请状态稳定。
        if not browser.execute_script("""return document.readyState === 'complete' &&
            !document.querySelector('main[aria-busy="true"], [componentkey="SearchResultsMainContent"][aria-busy="true"]')"""):
            waiting_for = "搜索页仍在加载"
            previous = None
            return None
        markup = browser.page_source
        empty = re.search(r"\b(?:no matching jobs|no results found|no jobs found|no jobs match|"
                          r"no results for|0 jobs found)\b|未找到符合|沒有符合|没有符合", text)
        try:
            cards = parse_listing(browser.current_url, markup)
        except ValueError:
            if not empty:
                waiting_for = "未识别到职位卡片或明确的空结果提示，请核对列表结构"
                previous = None
                return None
            cards = []
        if site == "linkedin" and any(j.get_platform_data("listing_layout") == "public" for j in cards):
            raise Pause("LinkedIn 返回访客页面，需要核对专用配置的登录状态")
        identity = tuple((j.get_platform_data("job_id"), j.title, j.company, j.apply_method,
                          j.date_posted, j.get_platform_data("card_text")) for j in cards)
        if identity != previous:
            waiting_for = f"已识别 {len(cards)} 张卡片，尚未连续读到相同的列表"
            previous = identity
            return None
        return Listing(cards, not cards or last_page(markup))

    try:
        return WebDriverWait(driver, 16).until(ready)
    except TimeoutException:
        if site == "jobsdb":
            raise Pause(f"JobsDB 第 {page} 页等待超时，{waiting_for}") from None
        raise Pause("无法识别稳定的职位列表，请核对登录和页面结构") from None


def folded_description(browser: WebDriver, body: WebElement) -> bool:
    """遇到折叠标记或隐藏正文就等待完整版本，不点击来源不明的链接。"""
    return browser.execute_script("""
        const body = arguments[0];
        if (body.closest('[aria-expanded="false"]') ||
            body.querySelector('[aria-expanded="false"], details:not([open])')) return true;
        // CSS 折叠和隐藏段落有时没有 aria-expanded。
        for (const item of [body, ...body.querySelectorAll('p, li, div, span, [hidden]')]) {
            if (!item.textContent.trim()) continue;
            const style = getComputedStyle(item);
            if (item.hidden || style.display === 'none' || style.visibility === 'hidden') return true;
            if (['hidden','clip'].includes(style.overflowY) && item.scrollHeight > item.clientHeight + 1)
                return true;
        }
        // 展开按钮也可能紧跟在正文末尾，限定在当前正文和相邻控件。
        const controls = body.parentElement.querySelectorAll('button, [role="button"], a, [aria-expanded]');
        for (const control of controls) {
            if (!control.getClientRects().length) continue;
            const title = (control.getAttribute('aria-label') || control.innerText || '').trim();
            if (/^(?:[.… ]*)(?:(?:see|read|show) more(?: about (?:this|the) job)?|顯示更多|显示更多|查看更多|展開|展开)$/i.test(title))
                return true;
        }
        return false;
    """, body)


ABOUT = '//h2[normalize-space(.)="About the job"]/../..//*[@data-testid="expandable-text-box"]'


def expand_linkedin(driver: WebDriver, url: str) -> bool:
    """一次轮询只尝试展开目标职位的正文。返回 True 后本次导航不再点击。"""
    def current_body() -> WebElement | None:
        if not same_search(url, driver.current_url):
            return None
        bodies = driver.find_elements(By.XPATH, ABOUT)
        return bodies[0] if len(bodies) == 1 and bodies[0].is_displayed() else None

    selector = '../descendant::button[@data-testid="expandable-text-button"]'
    try:
        body = current_body()
        if body is None:
            return False
        buttons = body.find_elements(By.XPATH, selector)
        if len(buttons) != 1 or not folded_description(driver, body):
            return False
        # WebDriver 默认滚到视口底部，LinkedIn 的悬浮消息栏可能遮住展开按钮。
        # 只调整位置，仍通过正常的可交互性检查点击，滚动后的节点须重新核对。
        driver.execute_script(
            "arguments[0].scrollIntoView({block:'center', inline:'nearest', behavior:'instant'})", buttons[0])
        before_action()
        # 交互间隔内 LinkedIn 会替换首屏节点，点击前重查身份和控件。
        inspect_page(driver, "linkedin")
        if current_body() != body or body.find_elements(By.XPATH, selector) != buttons:
            return False
        button = buttons[0]
        if (button.is_displayed() and button.is_enabled() and not button.get_attribute("formaction")
                and button.get_attribute("aria-disabled") != "true"
                and re.fullmatch(r"[.… ]*(?:(?:see |show |read )?more|查看更多|显示更多|顯示更多|展开|展開)",
                                 button.text.strip(), re.I)
                and folded_description(driver, body) and same_search(url, driver.current_url)):
            button.click()
            return True
    except (StaleElementReferenceException, ElementClickInterceptedException):
        # 未命中点击目标。由详情页的同一个等待循环重新定位，不保留失效的元素。
        return False
    return False


def read_detail(browser: WebDriver, card: Job, url: str) -> Job | None:
    """只读取当前可见详情，旧卡片、加载中或跳转期间的内容都不能用于评分。"""
    key = card.get_platform_data("job_id")
    current = browser.current_url
    if not browser.execute_script("""return document.readyState === 'complete' &&
        !document.querySelector('main[aria-busy="true"], [componentkey="SearchResultsMainContent"][aria-busy="true"]')"""):
        return None
    if card.platform == "jobsdb":
        if urlsplit(current).path.rstrip("/") != "/job/" + key:
            return None
        node = detail_panel(browser)
        if not node:
            return None
        # 页面上可能保留上个职位的隐藏副本。仍保留 canonical 的 ID 交叉校验。
        root = html.fragment_fromstring(node.get_attribute("outerHTML"), create_parent="div")
        for link in browser.find_elements(By.CSS_SELECTOR, 'link[rel="canonical"]'):
            root.append(html.Element("link", rel="canonical", href=link.get_attribute("href") or ""))
        job = parse_detail(root, key)
        if already_applied(node):
            job.apply_method = "Applied"
        bodies = node.find_elements(By.CSS_SELECTOR, '[data-automation="jobAdDetails"]')
    else:
        if not same_search(url, current):
            return None
        jobs = parse_listing(current, browser.page_source)
        job = next((item for item in jobs if item.get_platform_data("job_id") == key), None)
        bodies = browser.find_elements(By.XPATH, ABOUT)
    if not job or not job.description or len(bodies) != 1 or not bodies[0].is_displayed():
        return None
    if (not card.title or not card.company or job.title != card.title or job.company != card.company
            or job.get_platform_data("job_id") != key):
        return None
    # 取块级分隔后的文本，防止相邻段落拼成一个词。加载或折叠时不接受截断摘要。
    body = bodies[0]
    if body.find_elements(By.XPATH, 'ancestor-or-self::*[@aria-busy="true"] | .//*[@aria-busy="true"]'):
        return None
    if folded_description(browser, body):
        return None
    text = " ".join(body.text.split())
    if len(text) < 30 or text.endswith(("…", "...")) or browser.current_url != current:
        return None
    job.description = text
    return job


def detail(driver: WebDriver, task: Task, page: int, card: Job) -> Job | None:
    key = card.get_platform_data("job_id")
    url = card.link if card.platform == "jobsdb" else address(task.plan, task.keyword, page, key)
    before_action()
    driver.get(url)
    expanded = False
    previous = None
    stable = 0

    def ready(browser: WebDriver) -> Job | None:
        nonlocal previous, stable, expanded
        task.check()
        inspect_page(browser, card.platform)
        if card.platform == "linkedin" and not expanded:
            expanded = expand_linkedin(browser, url)
            if expanded:
                previous, stable = None, 0
                return None
        try:
            job = read_detail(browser, card, url)
        except (ValueError, StaleElementReferenceException):
            job = None
        if not job:
            previous, stable = None, 0
            return None
        # 首次出现正文时，账号的已投状态和后续段落仍可能在加载。
        identity = (job.description, job.apply_method, job.get_platform_data("apply_url"),
                    job.get_platform_data("detail_time"))
        stable = stable + 1 if identity == previous else 1
        previous = identity
        return job if stable >= 3 else None

    try:
        # LinkedIn 的加载、重定位和连续三次正文核验共用一个超时预算。
        timeout = 18 if card.platform == "linkedin" else 12
        return WebDriverWait(driver, timeout).until(ready)
    except TimeoutException:
        return None
