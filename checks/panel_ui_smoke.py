"""真实 Chrome 只访问临时回环工作台，模拟慢响应、断线和连续操作。"""
from datetime import datetime
import json
from pathlib import Path
from threading import Event, Thread
from time import sleep
from unittest.mock import Mock, patch

from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import Select, WebDriverWait

from src.panel.runner import Engine, Task
from src.panel.screening import Decision
from src.panel.server import Handler, Server
from src.panel.version import RUNNING
from src.utils.job import Job


class Demo(Engine):
    """用事件控制服务响应顺序，不依赖公网、私有履历或真实模型。"""

    def __init__(self) -> None:
        super().__init__(self.screen)
        self.release = Event()
        self.respond = Event()
        self.respond.set()
        self.requests: list[str] = []
        self.decisions: list[bool] = []
        self.outage = False
        self.delayed = False
        self.pending = Event()
        self.overlap = False
        self.snapshot_taken = Event()
        self.send_snapshot = Event()
        self.send_snapshot.set()
        self.frames: dict[str, str] = {}
        self.old_frame: dict[str, str] = {}
        self.holding_frame = Event()
        self.send_old_frame = Event()
        self.returned_wrong_token = Event()
        self.show_new_frame = Event()

    def preview(self, data: dict) -> dict[str, str]:
        frame = super().preview(data)
        if frame.get("job_id") == "301":
            self.old_frame = frame
            if not self.send_old_frame.is_set():
                self.holding_frame.set()
                self.send_old_frame.wait(8)
        elif data.get("job_id") == "302" and not self.show_new_frame.is_set():
            # 即使传回了当前职位 ID，前端也必须拒绝上一轮令牌。
            self.returned_wrong_token.set()
            return dict(self.old_frame, job_id="302")
        return frame

    def refresh(self, task: Task, key: str) -> None:
        browser = Mock(current_url=f"https://www.linkedin.com/jobs/view/{key}/")
        browser.find_elements.return_value = []
        browser.execute_cdp_cmd.return_value = {"data": self.frames[key]}
        task.preview.capture(browser, f"{key} · 模拟审阅")

    def screen(self, task: Task) -> None:
        if task.plan.submit:
            # 只模拟审阅令牌的生命周期，没有浏览器提交或任何远端操作。
            assert task.plan.platform == "linkedin" and task.plan.model == "router"
            for key in ("301", "302"):
                job = Job("Test " + key, "Example", "Hong Kong", "", "Easy Apply", "linkedin",
                          platform_specific_data={"job_id": key})
                self.decisions.append(task.confirm_submission(job, "AI", lambda: self.refresh(task, key)))
            return
        assert task.plan.model == "harness" and not task.plan.submit
        task.keyword = task.plan.keywords[0]
        task.observe({"101", "102"})
        for key, title in [("101", "Perception Engineer"), ("102", "Robotics Intern")]:
            method = "Quick Apply" if task.plan.platform == "jobsdb" else "Easy Apply"
            job = Job(title, "Example", "Hong Kong", "", method, task.plan.platform,
                      platform_specific_data={"job_id": key})
            if key == "101":
                task.explain(job, Decision(None, "项目有视觉模型评估证据", "engineering", action="strong", model_called=True))
                task.record(key, "matched")
            else:
                reason = "需确认是否在读"
                task.explain(job, Decision(None, reason, "engineering", action="review", model_called=True))
                task.follow_up(job, reason)
                task.record(key, "screen_review")
        while not self.release.wait(0.1):
            task.check()

    def command(self, action: str, data: dict) -> None:
        self.requests.append(action)
        if not self.respond.wait(8):
            raise ValueError("模拟命令超时")
        super().command(action, data)


class DemoHandler(Handler):
    def do_GET(self) -> None:
        engine = self.server.engine
        if self.path != "/api/status" or not isinstance(engine, Demo):
            super().do_GET()
            return
        if engine.outage:
            self.output({"error": "模拟断线"}, 503)
            return
        # 让状态响应比轮询间隔更慢，检查前端是否会一直丢弃收到的数据。
        data = engine.status()
        if not engine.send_snapshot.is_set():
            engine.snapshot_taken.set()
            engine.send_snapshot.wait(7)
        if engine.delayed:
            if engine.pending.is_set():
                engine.overlap = True
            engine.pending.set()
            sleep(2.5)
            engine.pending.clear()
        self.output(data)


def verify(driver: WebDriver, demo: Demo, port: int, folder: Path) -> None:
    wait = WebDriverWait(driver, 10, poll_frequency=0.1)
    errors: list[str] = []

    def element(key: str) -> WebElement:
        return driver.find_element("id", key)

    def check(condition: bool, name: str) -> None:
        if not condition:
            errors.append(name)
            print("FAIL", name, flush=True)

    def capture(label: str) -> None:
        assert driver.save_screenshot(str(folder / (label + ".png")))

    driver.get(f"http://127.0.0.1:{port}/")
    wait.until(lambda _: element("start").is_enabled())
    capture("01-default")
    for site in ("linkedin", "jobsdb"):
        driver.find_element("css selector", f'[data-site="{site}"]').click()
        check(element("model").get_attribute("value") == "harness", "default_" + site)
        check(not element("draft").is_selected(), "draft_off_" + site)
        if site == "jobsdb":
            check(element("jobsdbScreen").is_selected(), "jobsdb_screen_default")
            Select(element("model")).select_by_value("router")
            element("jobsdbDraft").click()
            check(not element("model").is_enabled() and element("model").get_attribute("value") == "harness",
                  "jobsdb_draft_model")
        else:
            element("draft").click()
            check(element("draftInfo").is_displayed(), "linkedin_draft_info")
        check(element("draft").is_selected() and "生成草稿" in element("start").text, "draft_on_" + site)
        capture("01-draft-" + site)
        if site == "jobsdb":
            element("jobsdbFull").click()
            check(element("submit").is_selected() and element("draft").is_selected(), "jobsdb_full")
            element("start").click()
            check("平台授权" in element("explain").text and "不逐份询问" in element("explain").text, "scope")
            capture("01-jobsdb-confirm")
            element("cancel").click()
            check(not demo.requests, "cancel_no_command")
            driver.find_element("css selector", '[data-site="linkedin"]').click()
            check(not element("submit").is_selected(), "linkedin_no_submit")
            driver.find_element("css selector", '[data-site="jobsdb"]').click()
            check(element("jobsdbScreen").is_selected(), "jobsdb_screen_reset")
        else:
            Select(element("model")).select_by_value("router")
            check(not element("draftBox").is_displayed() and not element("draft").is_selected(), "draft_clear_" + site)
            element("submit").click()
            check(element("submit").is_selected(), "manual_submit_" + site)
            Select(element("model")).select_by_value("harness")
        check(not element("submit").is_enabled(), "submit_disabled_" + site)
        check(not element("submit").is_selected(), "submit_clear_" + site)
        check("OpenRouter" in element("policy").text, "policy_" + site)
        capture("02-harness-" + site)
    driver.find_element("css selector", '[data-site="linkedin"]').click()
    check(element("hours").get_attribute("value") == "168", "platform_hours")
    check(element("model").get_attribute("value") == "harness", "draft_model")

    demo.outage = True
    wait.until(lambda _: "中断" in element("connection").text)
    capture("03-outage")
    check(not element("start").is_enabled(), "offline_start")
    demo.outage = False
    demo.delayed = True
    try:
        WebDriverWait(driver, 6).until(lambda _: element("start").is_enabled())
    except TimeoutException:
        check(False, "slow_poll_never_recovers")
    capture("04-slow-response")
    demo.delayed = False
    check(not demo.overlap, "status_overlap")
    wait.until(lambda _: element("start").is_enabled())

    for index, site in enumerate(("linkedin", "jobsdb"), 1):
        driver.find_element("css selector", f'[data-site="{site}"]').click()
        demo.respond.clear()
        demo.release.clear()
        element("jobsdbDraft" if site == "jobsdb" else "draft").click()
        # 保留开始命令之前的空闲快照，等命令完成后再送达。
        demo.snapshot_taken.clear()
        demo.send_snapshot.clear()
        assert demo.snapshot_taken.wait(5)
        button = element("start")
        button.click()
        wait.until(lambda _: len(demo.requests) >= index)
        check(not button.is_enabled(), "lock_while_waiting_" + site)
        button.click()
        capture("05-pending-" + site)
        demo.respond.set()
        wait.until(lambda _: demo.task is not None and demo.task.plan.platform == site)
        check(demo.task.plan.draft and not demo.task.plan.submit, "draft_plan_" + site)
        wait.until(lambda _: element("badge").text == "运行中")
        demo.send_snapshot.set()
        wait.until(lambda d: d.execute_script("return !polling"))
        check(not button.is_enabled(), "late_status_cannot_unlock_" + site)
        wait.until(lambda _: "需确认是否在读" in element("followList").text)
        check(demo.requests.count("start") == index, "unique_start_" + site)
        check(element("scanned").text == "2" and element("matched").text == "1", "counts_" + site)
        check(element("review").text == "1" and element("skipped").text == "1", "review_" + site)
        check("优先推荐" in element("events").text, "decision_" + site)
        check(site in element("followList").find_element("tag name", "a").get_attribute("href"),
              "followup_" + site)
        capture("06-running-" + site)
        demo.release.set()
        wait.until(lambda _: element("result").is_displayed())
        check(element("start").is_enabled() and not element("submit").is_enabled(), "completion_" + site)
        capture("07-result-" + site)
    # 注入两个虚构的审阅页，第一份跳过，第二份确认。确认期间再次点击不能作用到下一份。
    for key in ("301", "302"):
        demo.frames[key] = driver.execute_script("""
            const canvas = document.createElement('canvas');
            canvas.width=500; canvas.height=70;
            const ctx = canvas.getContext('2d');
            ctx.fillStyle='#f1f6f5'; ctx.fillRect(0,0,500,70);
            ctx.fillStyle='#105649'; ctx.font='bold 24px sans-serif';
            ctx.fillText('Local review '+arguments[0], 16, 45);
            return canvas.toDataURL('image/jpeg').split(',')[1];
        """, key)
    demo.send_old_frame.set()
    demo.command("start", dict(platform="linkedin", keywords=["Test"], hours=1, target=2,
                               model="router", submit=True))
    for index, (key, action) in enumerate([("301", "decline"), ("302", "approve")], start=1):
        wait.until(lambda _: key in element("candidateJob").text)
        if key == "301":
            driver.find_element("css selector", "#preview summary").click()
        else:
            check(not element("frame").is_displayed(), "previous_frame_during_switch")
            demo.send_old_frame.set()
            assert demo.returned_wrong_token.wait(5)
            wait.until(lambda d: d.execute_script("return !fetchingFrame"))
            check(not element("frame").get_dom_attribute("src"), "stale_token")
            capture("08-302-stale-rejected")
            demo.show_new_frame.set()
        wait.until(lambda _: key in element("frameInfo").text and element("frame").is_displayed())
        check(element("frame").get_dom_attribute("src").endswith(demo.frames[key]), "preview_" + key)
        capture("08-" + key + "-preview")
        if key == "301":
            demo.send_old_frame.clear()
            assert demo.holding_frame.wait(5)
        demo.respond.clear()
        element(action).click()
        wait.until(lambda _: demo.requests.count("decide") >= index)
        check(not element("frame").is_displayed(), "clear_on_decide_" + key)
        check(not element("approve").is_enabled() and not element("decline").is_enabled(),
              "review_controls_" + key)
        element("approve").click()
        capture("08-" + key + "-" + action)
        demo.respond.set()
    wait.until(lambda _: len(demo.decisions) == 2 and element("result").is_displayed())
    check(demo.decisions == [False, True] and demo.requests.count("decide") == 2, "single_decision")
    check(not element("submit").is_selected(), "submit_reset")
    capture("09-review-ended")
    print("requests", demo.requests, "issues", errors, flush=True)
    result = dict(commands=demo.requests, decisions=demo.decisions, errors=errors)
    (folder / "result.json").write_text(json.dumps(result, indent=2),
                                        encoding="utf-8")
    assert not errors, errors


def main() -> None:
    folder = Path("data_folder/harness/panel-ui") / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True)
    print(folder, flush=True)
    options = webdriver.ChromeOptions()
    for flag in ("--headless=new", "--window-size=1410,1250", "--disable-background-networking",
                 "--disable-sync", "--no-first-run", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"):
        options.add_argument(flag)
    cache = Path.home() / ".wdm/drivers/chromedriver/win64"
    drivers = sorted(cache.glob("*/chromedriver-win*/chromedriver.exe"))
    if not drivers:
        raise FileNotFoundError("未找到本机缓存的 ChromeDriver")
    demo = Demo()
    with Server(demo, 0) as server, webdriver.Chrome(service=Service(str(drivers[-1])), options=options) as driver:
        server.RequestHandlerClass = DemoHandler
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            # UI 测试期间其他模块可能在修改，隔离代码版本变化对模拟任务的影响。
            with patch("src.panel.server.fingerprint", return_value=RUNNING):
                verify(driver, demo, server.server_port, folder)
        finally:
            demo.respond.set()
            demo.release.set()
            demo.send_snapshot.set()
            demo.send_old_frame.set()
            if demo.task:
                demo.task.stop()
                demo.task.thread.join(3)
            server.shutdown()


if __name__ == "__main__":
    main()
