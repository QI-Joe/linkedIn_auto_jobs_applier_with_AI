"""通过现有 Selenium 读取当前站点的文档。原始页面只在本机内存中解析。"""
from pathlib import Path
from urllib.parse import urljoin

from lxml import html
from selenium.common.exceptions import NoSuchFrameException, StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support.ui import WebDriverWait

from src.frontend.catalog import SITES, parse
from src.frontend.controls import inventory
from src.frontend.materials import recommendation, saved_resumes

SCRIPT = Path(__file__).with_suffix(".js").read_text(encoding="utf8")


def read_document(driver: WebDriver, site: str) -> tuple[dict, list[dict]]:
    if not SITES[site].accepts(driver.execute_script("return location.href")):
        raise ValueError("当前标签已离开选定平台，请切回站内页面")
    snapshot = driver.execute_script(SCRIPT)
    docs = snapshot["documents"]
    page, root = parse(site, snapshot["url"], docs[0]["html"])
    page["source"] = snapshot["url"]
    return page, [dict(scope="document", root=root)] + [
        dict(scope=item["scope"], root=html.document_fromstring(item["html"])) for item in docs[1:]]


def stable_page(driver: WebDriver, site: str, wait: float = 12) -> tuple[dict, list[dict]]:
    previous = None
    last = None

    def ready(browser: WebDriver) -> tuple[dict, list[dict]] | None:
        nonlocal previous, last
        if not browser.execute_script("return document.readyState !== 'loading' && !document.querySelector('main[aria-busy=true]')"):
            return None
        page, docs = read_document(browser, site)
        if page["stage"] in {"blocked", "login", "expired"}:
            return page, docs
        if page["stage"] == "unknown":
            last = (page, docs)
            previous = None
            return None
        last = None
        identity = (page["source"], page["stage"], page["jobs"], page["next_url"])
        if previous == identity:
            return page, docs
        previous = identity
        return None

    try:
        return WebDriverWait(driver, wait).until(ready)
    except TimeoutException:
        if last and last[0]["source"] == driver.current_url:
            return last
        raise ValueError("页面仍在变化，等待加载完成后重新读取") from None


def capture(driver: WebDriver, site: str) -> dict:
    page, docs = stable_page(driver, site)
    page.update(site=site, controls=[], saved=[], warnings=[])
    # 只检查站内嵌入页。广告、验证组件和站外申请仅保留 iframe 入口。
    if page["stage"] not in {"blocked", "login"}:
        for index, frame in enumerate(driver.find_elements(By.TAG_NAME, "iframe")):
            try:
                src = frame.get_dom_attribute("src")
                if not src or not SITES[site].accepts(urljoin(page["source"], src)) or not frame.is_displayed():
                    continue
                driver.switch_to.frame(frame)
                if not SITES[site].accepts(driver.execute_script("return location.href")):
                    continue
                child, subdocs = read_document(driver, site)
                if child["stage"] in {"apply", "review", "login", "blocked"}:
                    page["stage"] = child["stage"]
                    page["jobs"], page["next_url"] = [], ""
                for item in subdocs:
                    docs.append(dict(scope=f"iframe[{index}]/{item['scope']}", root=item["root"]))
            except (StaleElementReferenceException, NoSuchFrameException):
                page["warnings"].append("内嵌页面已变化，请重新读取")
            finally:
                driver.switch_to.default_content()
    if driver.current_url != page["source"]:
        raise ValueError("读取期间页面发生跳转，请重新读取")
    return describe(page, docs)


def describe(page: dict, docs: list[dict]) -> dict:
    """实时页面和离线回放共用同一套字段提取与选版。"""
    for doc in docs:
        for item in inventory(doc["root"]):
            page["controls"].append(dict(item, scope=doc["scope"]))
        if page["stage"] in {"apply", "review"}:
            try:
                page["saved"].extend(dict(row, scope=doc["scope"]) for row in saved_resumes(doc["root"]))
            except (OSError, ValueError) as exc:
                page["warnings"].append(f"无法核对站内简历名称（{type(exc).__name__}）")
    for job in page["jobs"]:
        # 列表里显示的简短摘要不能代替详情。
        if job.get("description") and (page["stage"] == "detail" or "apply_method" in job):
            try:
                job["resume"] = recommendation(page["site"], job)
            except (OSError, ValueError) as exc:
                page["warnings"].append(f"无法核对本机简历或缓存（{type(exc).__name__}）")
    return page
