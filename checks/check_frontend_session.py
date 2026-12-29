"""通过真实面板 HTTP 和离线 DOM 走完搜索、切页、查看详情与手动表单读取。"""
from http.client import HTTPConnection
import json
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from checks.check_indeed_frontend import CARDS, POSTING, APPLY, DETAIL
from src.frontend.catalog import checked_detail, parse, search_plan
from src.frontend.capture import SCRIPT
from src.frontend.__main__ import replay
from src.frontend.session import Explorer, same_query
from src.panel.runner import Engine
from src.panel.server import Server


class Browser:
    """没有 click、send_keys 或 submit。意外操作直接使测试失败。"""
    def __init__(self) -> None:
        self.window_handles = ["list"]
        self.current_window_handle = "list"
        self.switch_to = self
        self.urls = {}
        self.history = []
        self.closed = False

    def new_window(self, kind: str) -> None:
        self.window_handles.append("detail")
        self.window("detail")

    def window(self, handle: str) -> None:
        self.current_window_handle = handle

    @property
    def current_url(self) -> str:
        return self.urls[self.current_window_handle]

    def set_page_load_timeout(self, seconds: int) -> None:
        pass

    def get(self, url: str) -> None:
        self.history.append(url)
        self.urls[self.current_window_handle] = url

    def find_elements(self, by: str, tag: str) -> list:
        return []

    def execute_script(self, script: str) -> bool | str | dict:
        if script == "return location.href":
            return self.current_url
        if script != SCRIPT:
            return True
        markup = CARDS
        if self.current_url == DETAIL:
            markup = POSTING
        if self.current_url.startswith(APPLY):
            markup = '<label>CV<input type="file"></label><button>Submit application</button>'
        return dict(url=self.current_url, documents=[dict(scope="document", html=markup)])

    def quit(self) -> None:
        self.closed = True


class SessionTests(TestCase):
    def test_replay(self) -> None:
        url = "https://jobs.ctgoodjobs.hk/jobs/python-jobs"
        markup = """<div id="job-list-pv"><div class="job-card">
        <a class="jc-position" href="/job/12345678/ai">AI Engineer</a></div></div>
        <button id="filter-exp-tab">Experience</button>
        <a aria-label="Go to next page" href="?page=2"></a>"""
        result = replay("ctgoodjobs", url, markup)
        self.assertEqual(result["stage"], "search")
        self.assertTrue(result["has_next"])
        self.assertEqual([c["action"] for c in result["controls"]], ["detail","filter","next"])

    def test_plan(self) -> None:
        terms = [" AI  Engineer ", "ai engineer", "機器學習工程師"]
        rows = search_plan("ctgoodjobs", terms)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["url"], "https://jobs.ctgoodjobs.hk/jobs/ai-engineer-jobs")
        for invalid in [[], ["  "], ["A/B"], ["ABC\n123"], [None], None]:
            with self.assertRaises(ValueError):
                search_plan("indeed", invalid)
        url = search_plan("indeed", ["AI engineer"])[0]["url"]
        self.assertTrue(same_query("indeed",url,url+"&vjk=0123456789abcdef"))
        self.assertFalse(same_query("indeed",url,url+"&q=Sales"))
        self.assertFalse(same_query("indeed",url,url+"&start=15"))
        self.assertEqual(parse("indeed",url,"<main>Loading</main>")[0]["stage"],"unknown")
        self.assertEqual(parse("indeed",url,"<main>No jobs found</main>")[0]["stage"],"empty")

    def test_no_arbitrary_navigation(self) -> None:
        for url in ["https://hk.indeed.com/apply", DETAIL+"&other=1", DETAIL.replace("hk.", "bad.")]:
            with self.assertRaises(ValueError):
                checked_detail("indeed", dict(id="0123456789abcdef", url=url))
        with self.assertRaises(ValueError):
            Explorer().command(dict(site="indeed", action="submit"))
        with self.assertRaises(ValueError):
            parse("indeed", "https://outside.invalid/", "<p>Stop</p>")

    def test_panel(self) -> None:
        server = Server(Engine(lambda task: self.fail("不能进入投递")), 0)
        Thread(target=server.serve_forever, daemon=True).start()
        browser = Browser()

        def post(action: str, status: int = 200, origin: bool = True, **extra: object) -> dict:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=6)
            headers = {"X-Panel":"local","Content-Type":"application/json"}
            if origin:
                headers["Origin"] = f"http://127.0.0.1:{server.server_port}"
            conn.request("POST", "/api/frontend", json.dumps(dict(action=action,site="indeed",**extra)), headers)
            res = conn.getresponse()
            data = json.loads(res.read())
            conn.close()
            self.assertEqual(res.status, status, data)
            return data

        try:
            with patch("src.panel.browser.open_browser",return_value=browser), patch(
                    "src.frontend.capture.recommendation",return_value={"version":"Agent","cached":True}):
                post("search",403,False,keyword="AI engineer")
                post("plan",400,terms=[])
                self.assertEqual(len(post("plan",terms=["AI engineer"])["rows"]),1)
                page = post("search",keyword="AI engineer")
                self.assertEqual(page["added"],2)
                self.assertTrue(page["has_next"])
                post("detail",400,id="invalid",revision=page["revision"])
                post("next",400,revision="old")
                post("submit",400)
                job = post("detail",id=page["jobs"][0]["id"],revision=page["revision"])
                self.assertTrue(job["jobs"][0]["resume"]["cached"])
                self.assertNotIn("source",job)
                self.assertEqual(job["stage"],"detail")
                browser.urls["detail"] = APPLY+"?token=private"
                form = post("read",tab=1)
                self.assertEqual(form["stage"],"review")
                self.assertNotIn("private",json.dumps(form))
                self.assertEqual([c["action"] for c in form["controls"]],["upload","submit"])
                back = post("list")
                self.assertEqual(back["added"],0)
                page2 = post("next",revision=back["revision"])
                self.assertIn("start=15",browser.current_url)
                self.assertFalse(page2["has_next"])
                self.assertEqual(len(browser.history),3)
                post("close")
                self.assertTrue(browser.closed)
                self.assertIsNone(server.engine.task)
        finally:
            server.shutdown()
            server.server_close()
