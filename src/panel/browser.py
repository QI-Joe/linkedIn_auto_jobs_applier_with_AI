"""面板按任务选择专用 Chrome 的显示模式。拒绝访问、登录失效或结构变化时停止轮询。"""
from dataclasses import dataclass
import re
import subprocess
from urllib.parse import urlsplit

from lxml import html
from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.remote.webdriver import WebDriver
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


def inspect_page(driver: WebDriver, site: str) -> str:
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

    def ready(browser: WebDriver) -> Listing | None:
        nonlocal previous
        task.check()
        text = inspect_page(browser, site)
        if site == "linkedin" and not same_search(target, browser.current_url):
            previous = None
            return None
        # 旧 DOM 或加载中的空占位不能被当成末页。等待卡片身份和申请状态稳定。
        if not browser.execute_script("""return document.readyState === 'complete' &&
            !document.querySelector('main[aria-busy="true"], [componentkey="SearchResultsMainContent"][aria-busy="true"]')"""):
            previous = None
            return None
        markup = browser.page_source
        empty = re.search(r"\b(?:no matching jobs|no results found|no jobs found|no jobs match|"
                          r"no results for|0 jobs found)\b|未找到符合|沒有符合|没有符合", text)
        try:
            cards = parse_listing(browser.current_url, markup)
        except ValueError:
            if not empty:
                previous = None
                return None
            cards = []
        if site == "linkedin" and any(j.get_platform_data("listing_layout") == "public" for j in cards):
            raise Pause("LinkedIn 返回访客页面，需要核对专用配置的登录状态")
        identity = tuple((j.get_platform_data("job_id"), j.apply_method, j.date_posted) for j in cards)
        if identity != previous:
            previous = identity
            return None
        return Listing(cards, not cards or last_page(markup))

    try:
        return WebDriverWait(driver, 16).until(ready)
    except TimeoutException:
        raise Pause("无法识别稳定的职位列表，请核对登录和页面结构") from None


def detail(driver: WebDriver, task: Task, page: int, card: Job) -> Job | None:
    key = card.get_platform_data("job_id")
    url = card.link if card.platform == "jobsdb" else address(task.plan, task.keyword, page, key)
    before_action()
    driver.get(url)

    def ready(browser: WebDriver) -> Job | None:
        task.check()
        inspect_page(browser, card.platform)
        current = urlsplit(browser.current_url)
        try:
            if card.platform == "jobsdb":
                if current.path.rstrip("/") != "/job/" + key:
                    return None
                node = detail_panel(browser)
                if not node:
                    return None
                job = parse_detail(html.fragment_fromstring(browser.page_source, create_parent="div"), key)
                if already_applied(node):
                    job.apply_method = "Applied"
            else:
                if not same_search(url, browser.current_url):
                    return None
                jobs = parse_listing(browser.current_url, browser.page_source)
                job = next((j for j in jobs if j.get_platform_data("job_id") == key), None)
        except ValueError:
            return None
        if not job or not job.description or not job.company or not job.title:
            return None
        if (card.title and job.title != card.title) or (card.company and job.company != card.company):
            return None
        return job

    try:
        return WebDriverWait(driver, 12).until(ready)
    except TimeoutException:
        return None
