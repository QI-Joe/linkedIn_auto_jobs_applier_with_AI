"""本地 Chrome 验收。检查两站异步详情和 JobsDB 每次点击，截图只来自虚构页面。"""
import argparse
from contextlib import nullcontext
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, PropertyMock, patch
from urllib.parse import quote

from selenium import webdriver
from selenium.webdriver.remote.webelement import WebElement

from checks.check_jobsdb_prepare import fake_matcher
from checks.panel_smoke import LI, LIST, MATERIALS, RESUME_ID, REVIEW, check_materials, offline_service
from src.harness import workflow
from src.harness.router import Router
from src.harness.screen import Fact, Profile
from src.jobsdb.text_application import job_documents
from src.panel import pipeline
from src.panel.browser import read_detail
from src.panel.config import Plan
from src.panel.models import Screen
from src.panel.runner import Task
from src.panel.screening import Decision
from src.preparation.attachments import UploadRecord
from src.preparation.history import JobHistory
from src.preparation.materials import digest
from src.utils.job import Job

STYLE = """
<meta charset="utf-8"><style>
body{font:18px/1.5 Arial;color:#173450;margin:36px;background:#f4f7fb}
main,article,section,form{background:white;padding:12px;margin:10px;border-radius:10px}
button,a{display:inline-block;color:white;background:#0066ab;border:0;padding:10px;margin:15px}
button:disabled{background:#838d98}label,select,span{margin:10px}
textarea{max-width:96%;padding:8px;font:15px/1.35 Arial}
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
""" + MATERIALS + """
<button data-testid="continue-button" onclick="show('apply/role-requirements')">Continue</button></div>
<div hidden id="apply/role-requirements"><h2>Employer questions</h2><form>
<label for="answer">Available for interview?</label>
<select id="answer" name="questionnaire.1" required onchange="changeButton()">
<option value="">Select</option><option value="yes">Yes</option><option value="no">No</option></select></form>
<button data-testid="continue-button" onclick="show('apply/profile')">Continue</button></div>
<div hidden id="apply/profile"><span data-automation="add-role">Add role</span>
<button data-testid="continue-button" onclick="show('apply/review')">Continue</button></div>
<div hidden id="apply/review"><h2>Review</h2>""" + REVIEW + """
<button data-testid="review-submit-application" onclick="show('apply/success')">Submit application</button></div>
<div hidden id="apply/success"><h2>Application received</h2><p>Receipt for job 123</p></div>
<script>
let steps = [], redraws = 0, profileRendered = false;
function show(id) {
  steps.push(id);
  if (id === 'apply/review') renderLetter();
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
        if failure == "truncated":
            # 输入和保存均正常，只有审阅页少了最后一行签名。
            page = page.replace("truncateReview = false", "truncateReview = true")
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


def sample_profile() -> Profile:
    return Profile(prefer=["Engineering"], avoid=[], facts={
        "python": Fact(heading="Python applications", detail="Built Python applications.",
                       short="Python", letter="I built Python applications."),
        "sql": Fact(heading="SQL pipelines", detail="Maintained SQL pipelines.",
                    short="SQL", letter="I maintained SQL pipelines."),
    })


def model_reply(stage: str, instruction: str, data: dict, **options: object) -> dict:
    """只替换模型服务，保留 Screen 的真实提取、复核、引文校验和决策。"""
    if stage in ("extract", "audit"):
        assert " ".join(data["description"].values()) == FULL
        return dict(role="engineering", preference="wanted", eligibility="clear", barrier=None,
                    duties=[dict(quote="@1", fact="python", fit="direct"),
                            dict(quote="@3", fact="sql", fit="direct")],
                    resume="Software", reason="Python and SQL experience verified")
    assert data["description"] == FULL
    if stage == "requirements":
        return dict(required_skills=["Python"], preferred_skills=[], keywords=["Python", "SQL"])
    if stage == "select":
        return dict(focus=["python", "sql"], keywords=["Python", "SQL"])
    raise AssertionError(f"不应调用模型阶段 {stage}")


def run(driver: webdriver.Chrome, output: Path, site: str, failure: str = "", headed: bool = False,
        *, first_upload: bool = False) -> None:
    output.mkdir(parents=True)
    # 模拟会话独立记录提交回执，共享同一草稿和首轮模拟上传留下的版本缓存。
    workspace = output.parent / "workspace"
    db = JobHistory(workspace / f"{output.name}.sqlite3")
    key = "123" if site == "jobsdb" else "42"
    router = Mock(spec=Router)
    router.ask.side_effect = model_reply
    matcher = fake_matcher(sample_profile())
    draft = workspace / "data_folder/harness/jobs" / site / key
    manifest = draft / "manifest.json"
    if site == "jobsdb":
        assert manifest.exists() == (not first_upload)
        previous_digest = digest(manifest) if not first_upload else ""
    plan = Plan.parse(dict(platform=site, hours=24 if site == "linkedin" else 336,
                           keywords=["AI engineering"], target=1, model="harness", draft=site == "jobsdb",
                           submit=site == "jobsdb", headless=not headed))
    task = Task(plan, pipeline.cycle)
    task.audit_path = output / "audit.jsonl"
    navigate = driver.get
    original_click = WebElement.click
    url = ""
    shots: list[str] = []
    scored: list[str] = []
    folded_checks = 0

    def capture(label: str) -> None:
        assert driver.execute_script("return location.protocol") == "data:"
        name = f"{len(shots):02d}-{label}.png"
        assert driver.save_screenshot(str(output / name))
        shots.append(name)

    def visit(target: str) -> None:
        nonlocal url
        url = target
        if "/job/123" in target or "currentJobId=42" in target:
            markup = delayed_page(site, failure)
            if first_upload:
                # 同名旧简历仍在页面。只有浏览器确实选到新文件后才创建本次编号。
                markup = markup.replace(RESUME_ID, "88888888-1234-1234-abcd-000000000000")
                markup = markup.replace('onchange="uploads++"', 'onchange="acceptFile(this)"')
                markup += """<script>
                function acceptFile(input) {
                  uploads++;
                  const r = document.createElement("input");
                  r.id="fresh"; r.type="radio"; r.name="resume"; r.value="%s";
                  const label=document.createElement("label");
                  label.htmlFor=r.id; label.textContent=input.files[0].name;
                  input.before(r,label); r.checked=true;
                }</script>""" % RESUME_ID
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
        if button.get_attribute("data-testid") == "cover-letter-write":
            name = "write-letter"
        if button.get_attribute("data-testid") == "review-submit-application":
            name = "submit"
        capture(name + "-before")
        original_click(button)
        capture(name + "-after")

    evaluate = Screen.evaluate

    def score(screen: Screen, job: Job) -> Decision:
        capture("scoring")
        assert (job.platform, job.get_platform_data("job_id"), job.title, job.company, job.description) == (
            site, key, "Engineer", "Example", FULL), job.description
        scored.append(job.description)
        return evaluate(screen, job)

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
         patch.object(workflow, "ROOT", workspace), \
         patch.object(workflow, "Matcher", return_value=matcher), \
         patch.object(workflow, "ensure_jobsdb_draft", wraps=workflow.ensure_jobsdb_draft) as ensure, \
         patch.object(workflow, "prepare_job", wraps=workflow.prepare_job) as prepare, \
         patch("src.panel.apply.job_documents", wraps=job_documents) as documents, \
         patch("src.harness.router.Router", return_value=router), \
         patch.object(Screen, "evaluate", score):
        pipeline.cycle(task)
        capture("final")
        assert ensure.call_count == documents.call_count == int(site == "jobsdb")
        assert prepare.call_count == matcher.tailor.call_count == matcher.pdf.call_count == int(first_upload)
        stages = [call.args[0] for call in router.ask.call_args_list]
        assert stages == ["extract", "audit"] + (["requirements", "select"] if first_upload else []), stages
        assert scored == [FULL] and folded_checks == 3
        saved = db.get(site, key)
        assert saved and saved.description == FULL
        steps = []
        materials = {"uploads": 0}
        if site == "jobsdb":
            if not first_upload:
                # 即使缓存可用，仍须回读同一份主简历并检查其内容是否改变。
                matcher.call.assert_called_once_with("get_resume", resume_id="master")
            assert manifest.is_file() and (first_upload or digest(manifest) == previous_digest)
            resume = draft / "CV.pdf"
            letter = (draft / "Cover-Letter.txt").read_text(encoding="utf-8")
            assert "Engineer position at Example" in letter
            for fact in sample_profile().facts.values():
                assert fact.letter in letter
            steps, redraws, rendered = driver.execute_script("return [steps,redraws,profileRendered]")
            expected = ["apply", "apply/role-requirements"]
            expected_review = ""
            if failure in ("", "truncated"):
                expected += ["apply/profile", "apply/review"]
                expected_review = letter
                assert rendered and redraws == 1
                if failure == "truncated":
                    expected_review = letter.removesuffix("Test Applicant")
                    assert expected_review != letter
                else:
                    expected.append("apply/success")
            if failure == "rollback":
                assert redraws == 1 and driver.execute_script("return answer.value") == "no"
            # 共用浏览器断言，以本轮实际生成的纯文本作为完整回读基准。
            with patch("checks.panel_smoke.LETTER", letter):
                materials = check_materials(driver, expected_review, int(first_upload))
            assert UploadRecord(site, resume, workspace / "resume_versions").identifier() == RESUME_ID
            assert steps == expected, (steps, expected)
            assert sum(name.endswith("-submit-before.png") for name in shots) == int(not failure)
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
                      scored=len(scored), collapsed_blocked=folded_checks, steps=steps, headed=headed,
                      counts=task.counts, screenshots=shots, model_stages=stages, **materials)
        if site == "jobsdb":
            report.update(draft="created" if prepare.called else "reused", cv_sha256=digest(resume),
                          manifest_sha256=digest(manifest))
            report.update(redraws=redraws, profile_rendered=rendered, failure=failure)
        (output / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(output.name, steps, task.counts, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--headed", action="store_true", help="显示本机 Chrome 窗口，仅访问合成测试页面")
    args = parser.parse_args()
    output = Path("data_folder/harness/fetch").resolve() / datetime.now().strftime("%Y%m%d-%H%M%S")
    output.mkdir(parents=True)
    print(output, flush=True)
    options = webdriver.ChromeOptions()
    if not args.headed:
        options.add_argument("--headless=new")
    for flag in ("--window-size=1080,940", "--disable-background-networking",
                 "--disable-sync", "--no-first-run", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"):
        options.add_argument(flag)
    with TemporaryDirectory(dir="log") as folder, webdriver.Chrome(
            service=offline_service(), options=options) as driver:
        root = Path(folder).resolve()
        (root / "env").mkdir()
        (root / "env/harness_profile.json").write_text(sample_profile().model_dump_json(), encoding="utf-8")
        (output / "workspace/env").mkdir(parents=True)
        (output / "workspace/env/matcher_id.txt").write_text("master", encoding="utf-8")
        (root / "env/panel_answers.json").write_text('{"Available for interview?":"Yes"}', encoding="utf-8")
        previous = Path.cwd()
        try:
            os.chdir(root)
            for trial in (1, 2):
                for site in ("jobsdb", "linkedin"):
                    run(driver, output / f"{site}-{trial}", site, headed=args.headed,
                        first_upload=site == "jobsdb" and trial == 1)
            for failure in ("invalid", "rollback", "truncated"):
                run(driver, output / f"jobsdb-{failure}", "jobsdb", failure=failure, headed=args.headed)
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    main()
