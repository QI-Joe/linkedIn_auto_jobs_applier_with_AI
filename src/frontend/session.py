"""工作台专用只读会话。可导航到搜索、下一页和职位，不执行网站控件。"""
from threading import Lock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from selenium.common.exceptions import InvalidSessionIdException, NoSuchWindowException, WebDriverException
from selenium.webdriver.remote.webdriver import WebDriver

from src.frontend.capture import capture
from src.frontend.catalog import GROUPS, SITES, checked_detail, search_plan


def same_query(site: str, target: str, actual: str) -> bool:
    if not SITES[site].accepts(actual):
        return False
    before, after = urlsplit(target), urlsplit(actual)
    if before.hostname != after.hostname or before.path.rstrip("/") != after.path.rstrip("/"):
        return False
    expected = parse_qs(before.query, keep_blank_values=True)
    received = parse_qs(after.query, keep_blank_values=True)
    key, default = ("start", "0") if site == "indeed" else ("page", "1")
    expected.setdefault(key, [default])
    received.setdefault(key, [default])
    return all(received.get(k) == value for k, value in expected.items() if k in {key, "q", "l"})


class Explorer:
    def __init__(self) -> None:
        self.lock = Lock()
        self.driver: WebDriver | None = None
        self.page: dict = {}
        self.seen: set[tuple[str, str]] = set()
        self.listing = ""
        self.detail = ""
        self.detail_url = ""
        self.term = ""
        self.target = ""

    def close(self) -> None:
        driver = self.driver
        self.driver = None
        self.page = {}
        self.seen.clear()
        self.listing = self.detail = self.detail_url = self.term = self.target = ""
        if driver is not None:
            driver.quit()

    def command(self, data: dict) -> dict:
        action = data.get("action")
        site = data.get("site")
        if action == "plan":
            return dict(groups=GROUPS, rows=search_plan(site, data.get("terms")))
        if action != "close" and (not isinstance(site, str) or site not in SITES):
            raise ValueError("未知站点")
        try:
            if action == "close":
                self.close()
                return dict(stage="closed")
            return self._read(site, data)
        except InvalidSessionIdException:
            self.close()
            raise ValueError("专用窗口已关闭，请重新搜索") from None
        except NoSuchWindowException:
            raise ValueError("标签页已关闭，请返回列表或关闭专用 Chrome 后重新搜索") from None
        except WebDriverException as exc:
            raise ValueError(f"浏览器读取失败（{type(exc).__name__}），请检查专用 Chrome 或关闭后重新搜索") from None

    def _read(self, site: str, data: dict) -> dict:
        action = data.get("action")
        expected_id = ""
        if action == "search":
            row = search_plan(site, [data.get("keyword")])[0]
            if self.driver is None:
                from src.panel.browser import open_browser
                self.driver = open_browser(headless=False)
                self.driver.set_page_load_timeout(35)
            if self.listing in self.driver.window_handles:
                self.driver.switch_to.window(self.listing)
                if not same_query(site, self.target, self.driver.current_url):
                    # 用户可能已把列表导航到申请页，保留可能未保存的手稿。
                    self.driver.switch_to.new_window("tab")
            elif self.listing:
                self.driver.switch_to.new_window("tab")
            self.listing = self.driver.current_window_handle
            self.term, self.target = row["keyword"], row["url"]
            self.page = {}
            self.driver.get(self.target)
        elif self.driver is None:
            raise ValueError("请先打开搜索页")
        elif action == "read":
            # 新页可能由用户手动打开；只读此专用窗口的指定标签，不扫描其他标签的内容。
            tabs = self.driver.window_handles
            index = data.get("tab")
            if index is not None:
                if type(index) is not int or not 0 <= index < len(tabs):
                    raise ValueError("标签页已变化，请重新读取")
                self.driver.switch_to.window(tabs[index])
        elif action == "list" and self.listing in self.driver.window_handles:
            self.driver.switch_to.window(self.listing)
        elif action in ("detail", "next"):
            if (self.page.get("stage") != "search" or self.page.get("site") != site
                    or data.get("revision") != self.page["revision"]
                    or self.driver.current_url != self.page["source"]):
                raise ValueError("搜索页已改变，请重新读取")
            if action == "next":
                url = self.page["next_url"]
                if not url or not SITES[site].accepts(url):
                    raise ValueError("未找到可核对的下一页链接")
                self.target = url
            else:
                row = next((job for job in self.page["jobs"] if job["id"] == data.get("id")), None)
                if not row:
                    raise ValueError("职位不在当前结果中")
                url = checked_detail(site, row)
                expected_id = row["id"]
                if self.detail in self.driver.window_handles and self.detail != self.listing:
                    self.driver.switch_to.window(self.detail)
                    if self.driver.current_url != self.detail_url:
                        self.driver.switch_to.new_window("tab")
                        self.detail = self.driver.current_window_handle
                else:
                    self.driver.switch_to.new_window("tab")
                    self.detail = self.driver.current_window_handle
                self.detail_url = url
            self.page = {}
            self.driver.get(url)
        else:
            raise ValueError("只支持查看搜索、职位和已打开页面")
        driver = self.driver
        self.page = {}
        result = capture(driver, site)
        if expected_id and result["stage"] == "detail" and result["jobs"][0]["id"] != expected_id:
            raise ValueError("跳转后的职位编号不一致")
        keyword = ""
        added = 0
        if result["stage"] in ("search", "empty"):
            if same_query(site, self.target, result["source"]):
                keyword = self.term
            elif action in ("next", "search"):
                raise ValueError("搜索关键词或页码改变，请检查专用窗口后重新读取")
            self.listing = driver.current_window_handle
            if self.detail == self.listing:
                self.detail = ""
            for job in result["jobs"]:
                key = (site, job["id"])
                job["fresh"] = key not in self.seen
                added += int(job["fresh"])
                self.seen.add(key)
        tabs = driver.window_handles
        result.update(revision=uuid4().hex, keyword=keyword, added=added, total=len(self.seen),
                      tabs=len(tabs), tab=tabs.index(driver.current_window_handle),
                      has_next=bool(result["next_url"]))
        self.page = result
        # 不回传搜索跟踪参数、登录回调和申请 session。
        return {key: value for key, value in result.items() if key not in {"source", "next_url"}}
