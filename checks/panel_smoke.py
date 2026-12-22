"""只打开本机 data: 页面，把两站从列表到回执的模拟流程写进临时库。"""
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread
from tempfile import TemporaryDirectory
from unittest.mock import PropertyMock, patch
from urllib.parse import parse_qs, quote, urlsplit

from selenium import webdriver
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from checks.browser_smoke import LINKEDIN_SAVED
from src.live_cli import _resolve_chrome_service
from src.panel import pipeline
from src.panel.config import Plan
from src.panel.retries import RetryQueue
from src.panel.screening import Decision
from src.panel.runner import Engine, Task
from src.panel.server import Server
from src.utils.job import Job
from src.preparation.history import JobHistory
from src.preparation.materials import digest
from src.utils.strings import DOCUMENT_STYLE
from src.utils.coverLetter import CoverLetterPDF

LIST = """
<article data-testid="job-card" data-job-id="123">
<span data-automation="jobTitle">Engineer</span><span data-automation="jobCompany">Example</span>
<span data-automation="jobListingDate">13d ago</span></article>"""
DETAIL = """
<div data-automation="jobDetailsPage">
<h1 data-automation="job-detail-title">Engineer</h1>
<span data-automation="advertiser-name">Example</span>
<div data-automation="jobAdDetails">Build Python AI applications and deliver software.</div>
<a data-automation="job-detail-apply" href="https://hk.jobsdb.com/job/123/apply"
   onclick="show('apply'); return false">Quick Apply</a></div>
<div hidden id="apply">
<input type="radio" id="saved" value="12345678-1234-1234-abcd-000000000000"><label for="saved">Resume.pdf</label>
<input id="resume-fileFile" type="file" data-testid="file-input" hidden>
<input id="coverLetter-fileFile" type="file" data-testid="file-input" hidden
       onchange="this.nextElementSibling.textContent=this.files[0].name"><span></span>
<button data-testid="continue-button" onclick="show('apply/profile')">Continue</button></div>
<div hidden id="apply/profile"><span data-automation="add-role">Add role</span>
<button data-testid="continue-button" onclick="show('apply/review')">Continue</button></div>
<div hidden id="apply/review"><span data-testid="resume-upload">Resume.pdf</span>
<span data-testid="cover-letter-upload"></span>
<button data-testid="review-submit-application" onclick="show('apply/success')">Submit application</button></div>
<script>
function show(id) {
  if (id === 'apply/review') {
    const fields = document.querySelectorAll('input[type=file]');
    if (fields[1].files[0].name!=="Cover Letter - Example.pdf") throw Error();
    if (fields[0].files.length || !document.querySelector('#saved').checked) throw Error();
    document.querySelector('[data-testid="cover-letter-upload"]').textContent = fields[1].files[0].name;
  }
  document.querySelectorAll('button[data-testid="continue-button"]').forEach(b=>{
    if(!b.parentElement.hidden) b.remove();
  });
  if (id !== 'apply/success') document.getElementById(id).hidden = false;
  document.title = id;
}
</script>"""
LI = """
<section componentkey="SearchResultsMainContent">
<div role="button" componentkey="job-card-component-ref-42">
<div><div><p><span aria-hidden="true">Engineer</span></p></div><div><p>Example</p></div></div>
<p>12 minutes ago</p><p>Easy Apply</p></div></section>
<a href="/jobs/view/42/">Engineer</a>
<section><div><h2>About the job</h2></div>
<p data-testid="expandable-text-box">Build Python AI applications and deliver software.</p></section>
"""


def verify(driver: WebDriver, temp: Path, platform: str, retry: bool = False) -> None:
    history = JobHistory(temp / ("retry.sqlite3" if retry else "mock.sqlite3"))
    if retry:
        item = Job("Engineer", "Example", "Hong Kong", "https://www.linkedin.com/jobs/view/42/",
                   "Easy Apply", "linkedin", platform_specific_data={"job_id": "42"})
        history.save([item], "sample")
        RetryQueue(history).schedule("42", Decision(9, "pass", "engineering", "Software"),
                                     datetime.now(timezone.utc))
    resume = Path("document_folder") / (DOCUMENT_STYLE["B"][0] + ".pdf")
    checksum = digest(resume)
    from src.preparation.attachments import UploadRecord
    if platform == "jobsdb":
        record = UploadRecord(platform, resume, temp / "resume_versions")
        record.reserve()
        record.confirm("12345678-1234-1234-abcd-000000000000")
    target_count = 2 if platform == "linkedin" and not retry else 1
    closed = []
    navigate = driver.get
    url = ""

    def local_page(target: str) -> None:
        nonlocal url
        if "/jobs/view/" in url:
            assert driver.title == "CLOSED", (url, driver.title)
            closed.append(url.split("/")[-2])
        url = target
        if platform == "jobsdb":
            markup = DETAIL if "/job/123" in url else LIST
        else:
            selected = parse_qs(urlsplit(url).query).get("currentJobId", ["42"])[0]
            card = LI[LI.index('<div role="button"'):LI.index("</section>")]
            markup = LI.replace("</section>", card.replace("ref-42", "ref-43") + "</section>", 1)
            markup = markup.replace("/view/42/", f"/view/{selected}/")
            if "/jobs/view/" in url:
                markup = LINKEDIN_SAVED.replace(".docx", ".pdf").replace(
                    "<h3>Your application was sent</h3>", "<h3>Your application was sent to Example!</h3>"
                    "<button aria-label=Dismiss></button><button>Update profile</button>")
                markup += """<script>document.addEventListener('click', e=>{
                    if(e.target.matches('button[aria-label=Dismiss]')){
                        e.target.closest('[data-testid=dialog]').remove(); document.title='CLOSED';
                    }
                    if(e.target.innerText==='Update profile') document.title='WRONG';
                });</script>"""
            if retry:
                assert "/jobs/view/42/" in url
                markup = "<title>Engineer | Example | LinkedIn</title>" + markup
        navigate("data:text/html;charset=utf-8," + quote(markup))

    def current() -> str:
        if driver.title.startswith("apply"):
            return "https://hk.jobsdb.com/job/123/" + driver.title
        if driver.execute_script("return location.href") == "about:blank":
            return "about:blank"
        return url

    setup = CoverLetterPDF.__init__

    def pdf_dir(op: CoverLetterPDF) -> None:
        setup(op)
        op.out_dir = str(temp)

    plan = Plan.parse(dict(platform=platform, hours=336 if platform == "jobsdb" else 1,
                           keywords=["AI engineering"], target=target_count, submit=True))
    task = Task(plan, pipeline.cycle)
    # 模拟外部数据，真正执行 DOM 操作、PDF 校验、历史限额和成功回执解析。
    with patch.object(driver, "get", local_page), \
         patch.object(type(driver), "current_url", new_callable=PropertyMock, side_effect=current), \
         patch.object(pipeline, "DEFAULT_HISTORY", history.path), \
         patch.object(pipeline.browser, "open_browser", return_value=nullcontext(driver)), \
         patch("src.panel.models.Screen.evaluate", return_value=Decision(9, "技能匹配", "engineering", "Software")), \
         patch("src.panel.models.Screen.__init__", return_value=None), \
         patch("src.utils.coverLetter.CoverLetterPDF.__init__", pdf_dir), \
         patch("src.panel.apply.load_answers", return_value={"Years?":"1","Language?":"English","Can you start?":"Yes"}), \
         patch("src.linkedin.resume_cache.remote_digest", side_effect=lambda d, row: (
             checksum if "Resume.pdf" in row.text else "different")):
        # 用本地模拟页验证 Chrome 截图能力及只读接口，不保存图像。
        if platform == "linkedin":
            url = "https://www.linkedin.com/jobs/search/"
            navigate("data:text/html,<p>preview</p>")
            task.preview.poll()
            task.preview.capture(driver, "test")
            assert task.preview.poll()["image"].startswith("/9j/")
            task.preview.clear()
        pipeline.cycle(task)
    assert task.counts["sent"] == target_count, task.snapshot()
    if platform == "linkedin":
        assert driver.title == "CLOSED", driver.title
        assert closed == ([] if retry else ["42"]), closed
        if not retry:
            assert history.get(platform, "43").apply_method == "Applied"
    key = "123" if platform == "jobsdb" else "42"
    assert history.get(platform, key).apply_method == "Applied"
    if retry:
        assert not RetryQueue(history).pending(datetime.now(timezone.utc))


def verify_decision_ui(driver: WebDriver) -> None:
    results = []

    def simulate(task: Task) -> None:
        results.append(task.plan.submit)

    engine = Engine(simulate)
    with Server(engine, 0) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            driver.get(f"http://127.0.0.1:{server.server_port}/")
            wait = WebDriverWait(driver, 10)
            wait.until(lambda d: d.find_element(By.ID, "start").is_enabled())
            assert len(driver.find_element(By.ID, "keywords").get_attribute("value").splitlines()) == 3
            assert driver.find_element(By.ID, "hours").get_attribute("value") == "168"
            assert not driver.find_elements(By.ID, "approval")
            driver.find_element(By.ID, "submit").click()
            driver.find_element(By.ID, "start").click()
            assert "自动提交" in driver.find_element(By.ID, "explain").text
            driver.find_element(By.ID, "accept").click()
            wait.until(lambda d: engine.status()["state"] == "done")
            assert results == [True]
        finally:
            if engine.task:
                engine.task.stop()
                engine.task.thread.join(3)
            server.shutdown()


def main() -> None:
    options = webdriver.ChromeOptions()
    for flag in ("--headless=new", "--disable-background-networking", "--disable-sync", "--no-first-run",
                 "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"):
        options.add_argument(flag)
    with TemporaryDirectory(dir="log") as folder, webdriver.Chrome(
            service=_resolve_chrome_service(), options=options) as driver:
        verify_decision_ui(driver)
        print("automatic submit UI local smoke OK")
        for site in ("jobsdb", "linkedin"):
            verify(driver, Path(folder).resolve(), site)
            print(site, "local smoke OK")
        verify(driver, Path(folder).resolve(), "linkedin", retry=True)
        print("linkedin priority retry local smoke OK")


if __name__ == "__main__":
    main()
