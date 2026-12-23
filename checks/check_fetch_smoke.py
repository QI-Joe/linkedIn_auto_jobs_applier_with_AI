"""本地 Chrome 验收。检查两站异步详情和 JobsDB 每次点击，截图只来自虚构页面。"""
from contextlib import nullcontext
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import PropertyMock, patch
from urllib.parse import quote

from selenium import webdriver
from selenium.webdriver.remote.webelement import WebElement

from checks.panel_smoke import LIST, LI, create_sample_materials
from src.live_cli import _resolve_chrome_service
from src.panel import pipeline
from src.panel.browser import read_detail
from src.panel.config import Plan
from src.panel.runner import Task
from src.panel.screening import Decision
from src.preparation.attachments import UploadRecord
from src.preparation.history import JobHistory
from src.utils.job import Job

STYLE = """
<meta charset="utf-8"><style>
body{font:18px/1.5 Arial;color:#173450;margin:36px;background:#f4f7fb}
main,article,section,form{background:white;padding:12px;margin:10px;border-radius:10px}
button,a{display:inline-block;color:white;background:#0066ab;border:0;padding:10px;margin:15px}
button:disabled{background:#838d98}label,select,span{margin:10px}
</style><small>LOCAL FIXTURE / Hong Kong</small>
"""
FULL = "Build Python AI applications. Test asynchronous search APIs. Maintain SQL pipelines."
JOBSDB = """
<div hidden data-automation="jobDetailsPage">
<div data-automation="jobAdDetails">A hidden job from the previous navigation.</div></div>
<div data-automation="jobDetailsPage">
<h1 data-automation="job-detail-title">Engineer</h1>
<span data-automation="advertiser-name">Example</span>
<p data-automation="jobAdDetails" id="body">Loading...</p>
<a href="https://hk.jobsdb.com/job/123/apply" data-automation="job-detail-apply"
 onclick="show('apply');return false">Quick Apply</a>
</div>
<div hidden id="apply"><h2>Resume &amp; cover letter</h2>
<input type="radio" id="saved" value="12345678-1234-1234-abcd-000000000000"><label for="saved">Resume.pdf</label>
<input id="resume-fileFile" type="file" data-testid="file-input" hidden>
<input id="coverLetter-fileFile" type="file" data-testid="file-input" hidden
 onchange="this.nextElementSibling.textContent=this.files[0].name;uploads++"><span></span>
<button data-testid="continue-button" onclick="show('apply/role-requirements')">Continue</button></div>
<div hidden id="apply/role-requirements"><h2>Employer questions</h2><form>
<label for="answer">Available for interview?</label>
<select id="answer" name="questionnaire.1" required onchange="changeButton()">
<option value="">Select</option><option value="yes">Yes</option><option value="no">No</option></select></form>
<button data-testid="continue-button" onclick="show('apply/profile')">Continue</button></div>
<div hidden id="apply/profile"><span data-automation="add-role">Add role</span>
<button data-testid="continue-button" onclick="show('apply/review')">Continue</button></div>
<div hidden id="apply/review"><h2>Review</h2><span data-testid="resume-upload">Resume.pdf</span>
<span data-testid="cover-letter-upload">Cover Letter - Example.pdf</span>
<button data-testid="review-submit-application" onclick="show('apply/success')">Submit application</button></div>
<div hidden id="apply/success"><h2>Application received</h2><p>Receipt for job 123</p></div>
<script>
let uploads = 0, steps = [], redraws = 0, profileRendered = false;
function show(id) {
  steps.push(id);
  document.title = id;
  function render() {
    for (const page of document.querySelectorAll('div[id]')) page.hidden = page.id !== id;
    if (id === 'apply/profile') profileRendered = true;
  }
  // URL 先到 profile，问题页旧按钮仍可点击。重复点击将被 steps 抓到。
  if (id === 'apply/profile') setTimeout(render, 900);
  else render();
}
function changeButton(){
  const btn = document.getElementById('apply/role-requirements').querySelector('button');
  btn.disabled = true;
  setTimeout(()=>{
    const fresh=btn.cloneNode(true);
    fresh.disabled=false;
    btn.replaceWith(fresh);
    redraws++;
  },900)
}
</script>
"""


def delayed_page(site: str, failure: str) -> str:
    if site == "jobsdb":
        page = JOBSDB
        if failure == "invalid":
            page = page.replace("btn.disabled = true;",
                                """answer.setAttribute("aria-invalid","true");
                                answer.insertAdjacentHTML("afterend","<strong>Invalid answer</strong>");""")
        if failure == "rollback":
            page = page.replace("redraws++;", 'redraws++; answer.value="no";')
    else:
        page = LI.replace('data-testid="expandable-text-box"', 'id="body" data-testid="expandable-text-box"')
        page = page.replace("Build Python AI applications and deliver software.", "Loading...")
    # 故意分批更新：一段旧的完整句子先出现，稍后才出现正确正文。
    return page + f"""<script>
    const jd=document.getElementById("body");
    setTimeout(()=>jd.textContent='An unrelated stale description from the previous job.',250);
    setTimeout(()=>{{
      jd.innerHTML='Build Python AI applications. Test asynchronous search APIs.' +
        '<span hidden> Maintain SQL pipelines.</span><button aria-expanded="false">See more</button>';
    }},1050);
    </script>"""


def run(driver: webdriver.Chrome, output: Path, site: str, failure: str = "") -> None:
    output.mkdir(parents=True)
    db = JobHistory(output / "history.sqlite3")
    key = "123" if site == "jobsdb" else "42"
    if site == "jobsdb":
        resume = next(Path("document_folder").glob("*.pdf"))
        cache = UploadRecord(site, resume, output / "resume_versions")
        cache.reserve()
        cache.confirm("12345678-1234-1234-abcd-000000000000")
    plan = Plan.parse(dict(platform=site, hours=24 if site == "linkedin" else 336,
                           keywords=["AI engineering"], target=1, submit=site == "jobsdb"))
    task = Task(plan, pipeline.cycle)
    navigate = driver.get
    original_click = WebElement.click
    url = ""
    shots: list[str] = []
    scored: list[str] = []
    folded_checks = 0

    def capture(label: str) -> None:
        name = f"{len(shots):02d}-{label}.png"
        assert driver.save_screenshot(str(output / name))
        shots.append(name)

    def visit(target: str) -> None:
        nonlocal url
        url = target
        if "/job/123" in target or "currentJobId=42" in target:
            markup = delayed_page(site, failure)
            label = "detail-loading"
        else:
            if site == "jobsdb":
                # 真实站点会将首页规范化，保留日期筛选并移除默认页码。
                url = target.removesuffix("&page=1")
                assert url != target and "daterange=14" in url
            markup = LIST if site == "jobsdb" else LI.split("<a href")[0]
            markup += '<button disabled aria-label="Next page">Last page</button>'
            label = "listing"
        navigate("data:text/html;charset=utf-8," + quote(STYLE + markup))
        capture(label)

    def current() -> str:
        if driver.title.startswith("apply"):
            return "https://hk.jobsdb.com/job/123/" + driver.title
        if driver.execute_script("return location.href") == "about:blank":
            return "about:blank"
        return url

    def click(button: WebElement) -> None:
        name = button.tag_name
        capture(name + "-before")
        original_click(button)
        capture(name + "-after")

    def score(job: Job) -> Decision:
        capture("scoring")
        assert (job.platform, job.get_platform_data("job_id"), job.title, job.company, job.description) == (
            site, key, "Engineer", "Example", FULL), job.description
        scored.append(job.description)
        return Decision(9, "Full text verified", "engineering", "Software")

    def observe_detail(browser: webdriver.Chrome, card: Job, target: str) -> Job | None:
        nonlocal folded_checks
        # 始终调用实际解析器。连续三次拒绝折叠版本后才让模拟站点提供全文。
        collapsed = browser.execute_script("return !!document.querySelector('#body [aria-expanded=false]')")
        result = read_detail(browser, card, target)
        if collapsed:
            assert result is None, "折叠正文不可进入评分"
            folded_checks += 1
            if folded_checks == 3:
                capture("collapsed-blocked")
                browser.execute_script("document.getElementById('body').textContent=arguments[0]", FULL)
        return result

    with patch.object(driver, "get", visit), \
         patch.object(pipeline.browser, "read_detail", side_effect=observe_detail), \
         patch.object(type(driver), "current_url", new_callable=PropertyMock, side_effect=current), \
         patch.object(WebElement, "click", click), \
         patch.object(pipeline, "DEFAULT_HISTORY", db.path), \
         patch.object(pipeline.browser, "open_browser", return_value=nullcontext(driver)), \
         patch("src.panel.models.Screen.__init__", return_value=None), \
         patch("src.panel.models.Screen.evaluate", side_effect=score):
        pipeline.cycle(task)
        capture("final")
        assert scored == [FULL] and folded_checks == 3
        saved = db.get(site, key)
        assert saved and saved.description == FULL
        steps = []
        uploads = 0
        if site == "jobsdb":
            steps, uploads, redraws, rendered = driver.execute_script("return [steps,uploads,redraws,profileRendered]")
            expected = ["apply", "apply/role-requirements"]
            if not failure:
                expected += ["apply/profile", "apply/review", "apply/success"]
                assert rendered and redraws == 1
            if failure == "rollback":
                assert redraws == 1 and driver.execute_script("return answer.value") == "no"
            assert steps == expected and uploads == 1, (steps, uploads)
            assert task.counts["sent"] == int(not failure), task.snapshot()
            assert task.counts["review"] == int(bool(failure))
            assert (saved.apply_method == "Applied") == (not failure)
        else:
            assert task.counts["matched"] == 1 and task.counts["sent"] == 0
            # 故意把选中的详情链接改成另一岗位，保护评分入口。
            driver.execute_script("document.querySelector('a').href='/jobs/view/999/'")
            assert read_detail(driver, saved, url) is None
            capture("wrong-job-blocked")
        report = dict(site=site, id=key, title=saved.title, company=saved.company, description=saved.description,
                      scored=len(scored), collapsed_blocked=folded_checks, steps=steps, uploads=uploads,
                      counts=task.counts, screenshots=shots)
        if site == "jobsdb":
            report.update(redraws=redraws, profile_rendered=rendered, failure=failure)
        (output / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(output.name, steps, task.counts, flush=True)


def main() -> None:
    output = Path("data_folder/harness/fetch").resolve() / datetime.now().strftime("%Y%m%d-%H%M%S")
    output.mkdir(parents=True)
    print(output, flush=True)
    options = webdriver.ChromeOptions()
    for flag in ("--headless=new", "--window-size=960,760", "--disable-background-networking",
                 "--disable-sync", "--no-first-run", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"):
        options.add_argument(flag)
    with TemporaryDirectory(dir="log") as folder, webdriver.Chrome(
            service=_resolve_chrome_service(), options=options) as driver:
        root = Path(folder).resolve()
        create_sample_materials(root)
        (root / "env/panel_answers.json").write_text('{"Available for interview?":"Yes"}', encoding="utf-8")
        previous = Path.cwd()
        try:
            os.chdir(root)
            for trial in (1, 2):
                for site in ("jobsdb", "linkedin"):
                    run(driver, output / f"{site}-{trial}", site)
            for failure in ("invalid", "rollback"):
                run(driver, output / f"jobsdb-{failure}", "jobsdb", failure=failure)
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    main()
