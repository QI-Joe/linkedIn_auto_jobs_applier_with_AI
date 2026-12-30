"""隔离 Chrome，只访问本机工作台及内嵌样本，无公网请求、无上传。"""
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.parse import quote

from lxml import html
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait

from checks.check_frontend_session import Browser
from src.frontend.capture import SCRIPT
from src.frontend.controls import inventory
from src.panel.runner import Engine
from src.panel.server import Server


class PublicFixtures(Browser):
    """按当前站点回放列表和详情，不向浏览器提供任何投递操作。"""
    def execute_script(self, script: str) -> bool | str | dict:
        page = super().execute_script(script)
        if script != SCRIPT or not isinstance(page, dict):
            return page
        doc = page["documents"][0]
        if "jobs.ctgoodjobs.hk" not in self.current_url:
            # Indeed 样本分页参数要和面板实际输入的关键词保持一致。
            doc["html"] = doc["html"].replace("q=AI+engineer", "q=AI+Engineer")
        elif "/job/" in self.current_url:
            doc["html"] = """<h1>AI Engineer</h1><div class="company-name">Example</div>
            <div class="job-description">Build LLM agents in Python.</div>
            <a href="https://www.ctgoodjobs.hk/ctjob/apply/jobApply.asp?m_jobid=12345678">Apply Now</a>"""
        else:
            doc["html"] = """<div id="job-list-pv"><div class="job-card">
            <a class="jc-position" href="/job/12345678/ai">AI Engineer</a></div></div>
            <button>Experience</button><a aria-label="Go to next page" href="?page=2"></a>"""
        return page


def main() -> None:
    options = webdriver.ChromeOptions()
    for flag in ("--headless=new", "--window-size=1360,960", "--disable-background-networking", "--disable-sync",
                 "--no-first-run", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"):
        options.add_argument(flag)
    cache = Path.home() / ".wdm/drivers/chromedriver/win64"
    drivers = sorted(cache.glob("*/chromedriver-win*/chromedriver.exe"))
    if not drivers:
        raise FileNotFoundError("未找到本机缓存的 ChromeDriver")
    with Server(Engine(lambda task: None), 0) as server, webdriver.Chrome(
            service=Service(str(drivers[-1])), options=options) as driver:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            fixture = """<style>.gone{display:none}</style><button class="gone">Save job</button>
            <input type="email" value="private@example.com"><div id="host"></div>
            <script>document.getElementById("host").attachShadow({mode:"open"}).innerHTML =
            '<button>Apply Now</button>';</script>"""
            driver.get("data:text/html;charset=utf-8," + quote(fixture))
            docs = driver.execute_script(SCRIPT)["documents"]
            assert len(docs) == 2 and "private@example.com" not in str(docs)
            assert inventory(html.document_fromstring(docs[0]["html"]))[0]["hidden"]
            assert inventory(html.document_fromstring(docs[1]["html"]))[0]["action"] == "apply"
            print("OK snapshot / CSS / shadow DOM")
            driver.get(f"http://127.0.0.1:{server.server_port}/")
            wait = WebDriverWait(driver, 8)
            driver.find_element("css selector", "a.browse").click()
            wait.until(lambda d: len(d.find_elements("css selector", "#queue button")) == 3)
            with patch("src.panel.browser.open_browser",return_value=PublicFixtures()), patch(
                    "src.frontend.capture.recommendation",return_value=dict(version="Agent",cached=True,reason="test")):
                driver.find_element("css selector", "#queue button").click()
                wait.until(lambda d: len(d.find_elements("css selector", "#results article")) == 2)
                driver.find_element("css selector", "#results button").click()
                wait.until(lambda d: "命中缓存" in d.find_element("id","results").text)
                driver.find_element("id", "list").click()
                wait.until(lambda d: d.find_element("id","next").is_enabled())
                driver.find_element("id", "next").click()
                wait.until(lambda d: d.find_element("id","read").is_enabled() and not d.find_element("id","next").is_enabled())
                assert "新增 0" in driver.find_element("id","status").text
                driver.find_element("id","close").click()
                wait.until(lambda d: "已关闭" in d.find_element("id","status").text)
                driver.find_element("css selector", "[data-site=ctgoodjobs]").click()
                wait.until(lambda d: "ai-engineer-jobs" in d.find_element("id","queue").text)
                driver.find_element("css selector", "#queue button").click()
                wait.until(lambda d: "12345678" in d.find_element("id", "results").text)
                driver.find_element("css selector", "#results button").click()
                wait.until(lambda d: "命中缓存" in d.find_element("id", "results").text)
                assert "apply" in driver.find_element("id", "items").text
                driver.find_element("id", "list").click()
                wait.until(lambda d: d.find_element("id", "next").is_enabled())
                driver.find_element("id", "next").click()
                wait.until(lambda d: d.find_element("id","read").is_enabled() and not d.find_element("id","next").is_enabled())
                assert "新增 0" in driver.find_element("id", "status").text
                driver.set_window_size(390, 800)
                assert driver.execute_script("return document.documentElement.scrollWidth <= innerWidth")
                assert server.engine.task is None
                print("OK panel / search / detail / CV / list / next / close / CTgoodjobs / mobile")
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
