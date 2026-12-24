"""只打开本机 data: 页面，把两站从列表到回执的模拟流程写进临时库。"""
from contextlib import nullcontext
import os
from datetime import datetime, timezone
from pathlib import Path
from shutil import which
from threading import Thread
from tempfile import TemporaryDirectory
from unittest.mock import Mock, PropertyMock, patch
from urllib.parse import parse_qs, quote, urlsplit

from reportlab.pdfgen.canvas import Canvas
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import Select, WebDriverWait

from checks.browser_smoke import LINKEDIN_SAVED
from src.harness.screen import Assessment, Fact, Finding, Profile, Verdict
from src.panel import pipeline
from src.panel.config import Plan
from src.panel.retries import RetryQueue
from src.panel.screening import Decision
from src.panel.runner import Engine, Task
from src.panel.server import Server
from src.utils.job import Job
from src.preparation.history import JobHistory
from src.preparation.materials import digest

RESUME_ID = "12345678-1234-1234-abcd-000000000000"
LETTER = (
    "Dear Example hiring team,\n\n"
    "I am applying for the Engineer position at Example. I built Python applications "
    "and tested asynchronous search APIs. I also maintained SQL pipelines.\n\n"
    "I would welcome the opportunity to discuss these projects.\n\n"
    "Best regards,\nDemo Applicant"
)

# 两份同名简历，只有第二份的 UUID 登记在本地。输入后模拟受控表单重新渲染。
MATERIALS = """
<input type="radio" id="stale" name="resume" value="99999999-1234-1234-abcd-000000000000">
<label for="stale">Resume.pdf</label>
<input type="radio" id="saved" name="resume" value="12345678-1234-1234-abcd-000000000000">
<label for="saved">Resume.pdf</label>
<input id="resume-fileFile" type="file" data-testid="file-input" hidden onchange="uploads++">
<button type="button" data-testid="cover-letter-write" onclick="openLetter()">Write a cover letter</button>
<textarea hidden name="coverLetter" aria-label="Cover letter" rows="10" cols="82"
          oninput="writeLetter(this)"></textarea>
<script>
let uploads = 0, letterInputs = 0, letterRedraws = 0, letterTimer;
let savedLetter = '', truncateReview = false;
function openLetter() {
  document.querySelector('textarea[name="coverLetter"]').hidden = false;
}
function writeLetter(field) {
  letterInputs++;
  const next = field.closest('#apply').querySelector('[data-testid="continue-button"]');
  next.disabled = true;
  const typed = field.value;
  clearTimeout(letterTimer);
  letterTimer = setTimeout(() => {
    const fresh = field.cloneNode(true);
    fresh.value = typed;
    field.replaceWith(fresh);
    savedLetter = typed;
    letterRedraws++;
    next.disabled = false;
  }, 250);
}
function renderLetter() {
  const review = document.querySelector('[data-testid="cover-letter-text"]');
  review.textContent = truncateReview ? savedLetter.slice(0, -14) : savedLetter;
}
</script>
"""

REVIEW = """
<span data-testid="resume-upload">Resume.pdf</span>
<p data-testid="cover-letter-text" style="white-space:pre-wrap"></p>
"""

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
""" + MATERIALS + """
<button data-testid="continue-button" onclick="show('apply/profile')">Continue</button></div>
<div hidden id="apply/profile"><span data-automation="add-role">Add role</span>
<button data-testid="continue-button" onclick="show('apply/review')">Continue</button></div>
<div hidden id="apply/review">""" + REVIEW + """
<button data-testid="review-submit-application" onclick="show('apply/success')">Submit application</button></div>
<div hidden id="apply/success">Application received</div>
<script>
function show(id) {
  if (id === 'apply/review') renderLetter();
  for (const page of document.querySelectorAll('div[id]')) page.hidden = page.id !== id;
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


def create_sample_materials(root: Path) -> None:
    """与运行目录隔离，测试无需读取真实简历、联系方式和站内缓存。"""
    documents = root / "document_folder"
    documents.mkdir()
    profile = root / "env"
    profile.mkdir()
    (profile / "plain_text_resume.yaml").write_text(
        "personal_information:\n  name: Demo\n  surname: Applicant\n  email: demo@example.com\n"
        "resume_versions:\n  Software:\n    file: Resume.pdf\n"
        "experience_details:\n  - key_responsibilities:\n"
        "      - I built Python applications.\n      - I maintained SQL pipelines.\n"
        "confirmed_answers:\n  'Available for interview?': 'Yes'\n",
        encoding="utf-8",
    )
    pdf = Canvas(str(documents / "Resume.pdf"))
    pdf.drawString(72, 720, "Demo Applicant - Python Engineer")
    pdf.showPage()
    pdf.drawString(72, 720, "Demo Applicant - Selected projects")
    pdf.save()


def sample_documents(job: Job, choice: str) -> tuple[Path, str]:
    """只允许使用临时工作目录里为本次模拟生成的材料。"""
    assert (job.title, job.company, choice) == ("Engineer", "Example", "Software")
    resume = Path.cwd() / "document_folder" / "Resume.pdf"
    assert resume.is_file()
    return resume, LETTER


def check_materials(driver: WebDriver, expected_review: str, uploads: int = 0) -> dict:
    """审阅页和输入值分别核对，除换行符外不能忽略缺字、空行或空格。"""
    values = driver.execute_script("""
        return {
            selected: document.querySelector('input[name=resume]:checked')?.value,
            uploads, letterInputs, letterRedraws, savedLetter,
            typed: document.querySelector('textarea[name=coverLetter]').value,
            review: document.querySelector('[data-testid="cover-letter-text"]').textContent
        };
    """)
    assert values["selected"] == RESUME_ID and values["uploads"] == uploads, values
    assert values["letterInputs"] > 0 and values["letterRedraws"] > 0, values
    for key in ("typed", "savedLetter"):
        assert values[key].replace("\r\n", "\n") == LETTER, values
    review = values["review"].replace("\r\n", "\n")
    assert review == expected_review, values
    return dict(resume_id=values["selected"], uploads=values["uploads"],
                letter_inputs=values["letterInputs"], letter_redraws=values["letterRedraws"],
                letter_chars=len(LETTER), review_chars=len(review), review_matches=review == LETTER)


def offline_service() -> Service:
    """离线用例只使用已安装的 ChromeDriver，避免自动联网下载。"""
    installed = which("chromedriver")
    if installed:
        return Service(installed)
    cache = Path.home() / ".wdm/drivers/chromedriver/win64"
    drivers = sorted(cache.glob("*/chromedriver-win*/chromedriver.exe"))
    if not drivers:
        raise FileNotFoundError("请先安装本机 ChromeDriver，离线测试不会联网下载")
    return Service(str(drivers[-1]))


def verify(driver: WebDriver, temp: Path, platform: str, retry: bool = False) -> None:
    history = JobHistory(temp / ("retry.sqlite3" if retry else "mock.sqlite3"))
    if retry:
        item = Job("Engineer", "Example", "Hong Kong", "https://www.linkedin.com/jobs/view/42/",
                   "Easy Apply", "linkedin", platform_specific_data={"job_id": "42"})
        item.date_posted = "5 minutes ago"
        history.save([item], "browser-detail")
        RetryQueue(history).schedule("42", Decision(9, "pass", "engineering", "Software"),
                                     datetime.now(timezone.utc))
    resume = temp / "document_folder" / "Resume.pdf"
    checksum = digest(resume)
    from src.preparation.attachments import UploadRecord
    if platform == "jobsdb":
        record = UploadRecord(platform, resume, temp / "resume_versions")
        record.reserve()
        record.confirm(RESUME_ID)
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

    jobsdb = platform == "jobsdb"
    plan = Plan.parse(dict(platform=platform, hours=408 if jobsdb else 168,
                           keywords=["AI engineering"], target=target_count, submit=True,
                           model="harness" if jobsdb else "deepseek", draft=jobsdb))
    decision = Decision(9, "技能匹配", "engineering", "Software")
    profile = Profile(prefer=["Python"], avoid=[], facts={
        "demo": Fact(heading="Demo", detail="Built Python AI applications.", short="Python")
    })
    if jobsdb:
        assessment = Assessment(role="engineering", preference="wanted", eligibility="clear", barrier=None,
                                duties=[Finding(quote="@1", fact="demo", fit="direct")],
                                resume="Software", reason="技能匹配")
        verdict = Verdict("strong", assessment.reason, ("demo",), assessment, model_called=True)
        decision = Decision(None, verdict.reason, assessment.role, assessment.resume, verdict.action,
                            verdict.evidence, model_called=True, verdict=verdict)
    # 将模型边界放在 Screen 外层，避免读取真实 profile 和 OpenRouter 凭据。
    screen = Mock(profile=profile, router=Mock(spec_set=[]))
    screen.evaluate.return_value = decision
    task = Task(plan, pipeline.cycle)
    # 材料和评分均为本地模拟，实际执行 DOM 操作、缓存检查及回执解析。
    with patch.object(driver, "get", local_page), \
         patch.object(type(driver), "current_url", new_callable=PropertyMock, side_effect=current), \
         patch.object(pipeline, "DEFAULT_HISTORY", history.path), \
         patch.object(pipeline.browser, "open_browser", return_value=nullcontext(driver)), \
         patch.object(pipeline, "Screen", return_value=screen), \
         patch("src.harness.application.ensure_materials", return_value="reused") as prepare, \
         patch("src.panel.apply.job_documents", side_effect=sample_documents) as documents, \
         patch.object(task, "confirm_submission", return_value=True) as confirm, \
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
        assert screen.evaluate.call_count == (0 if retry else target_count)
        assert prepare.call_count == int(jobsdb)
        assert documents.call_count == int(platform == "jobsdb")
        if platform == "jobsdb":
            check_materials(driver, LETTER)
    assert confirm.call_count == (0 if jobsdb else target_count)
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
    jobsdb_plans: list[tuple[str, bool, bool]] = []

    def simulate(task: Task) -> None:
        if task.plan.platform == "jobsdb":
            jobsdb_plans.append((task.plan.model, task.plan.draft, task.plan.submit))
            return
        for key in ("111", "222"):
            job = Job("Demo", "Example", "Hong Kong", "", "Easy Apply", "linkedin",
                      platform_specific_data={"job_id": key})
            results.append(task.confirm_submission(job, "AI", task.check))

    engine = Engine(simulate)
    with Server(engine, 0) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            driver.get(f"http://127.0.0.1:{server.server_port}/")
            wait = WebDriverWait(driver, 10)
            wait.until(lambda d: d.find_element(By.ID, "start").is_enabled())
            assert len(driver.find_element(By.ID, "keywords").get_attribute("value").splitlines()) == 3
            engine.command("start", dict(platform="linkedin", keywords=["AI"], hours=1, target=2, submit=True))
            for key, action in [("111", "decline"), ("222", "approve")]:
                wait.until(lambda d: key in d.find_element(By.ID, "candidateJob").text)
                driver.find_element(By.ID, action).click()
            wait.until(lambda d: engine.status()["state"] == "done")
            assert results == [False, True]
            wait.until(lambda d: d.find_element(By.ID, "start").is_enabled())
            driver.find_element(By.CSS_SELECTOR, '[data-site="jobsdb"]').click()
            # 最终断言以 Engine 收到的计划为准，不能只看页面上的按钮文案。
            for index, mode in enumerate(("jobsdbScreen", "jobsdbDraft", "jobsdbFull")):
                assert driver.find_element(By.ID, "jobsdbScreen").is_selected()
                Select(driver.find_element(By.ID, "model")).select_by_value("router")
                driver.find_element(By.ID, mode).click()
                driver.find_element(By.ID, "start").click()
                if mode == "jobsdbFull":
                    wait.until(lambda d: d.find_element(By.ID, "confirm").is_displayed())
                    assert "平台授权" in driver.find_element(By.ID, "explain").text
                    driver.find_element(By.ID, "cancel").click()
                    assert len(jobsdb_plans) == index
                    driver.find_element(By.ID, "start").click()
                    driver.find_element(By.ID, "accept").click()
                wait.until(lambda d: len(jobsdb_plans) == index + 1 and engine.status()["state"] == "done"
                           and d.find_element(By.ID, "start").is_enabled()
                           and d.find_element(By.ID, "jobsdbScreen").is_selected())
            assert jobsdb_plans == [("router", False, False), ("harness", True, False), ("harness", True, True)]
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
            service=offline_service(), options=options) as driver:
        verify_decision_ui(driver)
        print("approval UI local smoke OK")
        root = Path(folder).resolve()
        create_sample_materials(root)
        # 表单逻辑按当前目录读取 env/，模拟记录也应随临时目录清理。
        previous = Path.cwd()
        try:
            os.chdir(root)
            for site in ("jobsdb", "linkedin"):
                verify(driver, root, site)
                print(site, "local smoke OK")
            verify(driver, root, "linkedin", retry=True)
            print("linkedin priority retry local smoke OK")
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    main()
