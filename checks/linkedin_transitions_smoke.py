"""真实无头 Chrome，只加载合成页面。每次在独立目录写出点击前后截图和判定证据。"""
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import PropertyMock, patch
from urllib.parse import quote

from reportlab.pdfgen.canvas import Canvas
from selenium import webdriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from checks.linkedin_upload_smoke import PAGE
from src.linkedin.profile_cards import check_cards
from src.panel.linkedin_answers import LinkedInAnswers
from src.linkedin.review import Package, ReviewTrace, review
from src.live_cli import _resolve_chrome_service
from src.preparation.history import JobHistory
from src.preparation.materials import digest
from src.utils.job import Job

OUTPUT = Path("data_folder/harness/linkedin")
# 复用现有动态简历选择器样本。表单刻意重复使用同名按钮、题组和选项。
MARKUP = r"""
<!doctype html><meta charset="utf-8"><style>
body{font:18px/1.5 Arial;background:#eff2f4;color:#173451;margin:36px 70px}
main,button{border-radius:10px}main{background:white;padding:8px 26px}
button{background:#1456b7;color:white;border:0;padding:10px 22px;margin:12px;font:inherit}
button:disabled{opacity:.6}input,select,label{font:inherit;margin:8px}
[role=alert]{color:#ab2211}small{color:#57687b}h2{margin:6px 0}
</style>
<small>OFFLINE FORM TEST &nbsp; / &nbsp; No account or external connection</small>
<h2>Engineer &middot; Example</h2>
""" + PAGE + r"""
<script>
const mode = 'SCENARIO';
const clicks = [];
let screenName = 'entry';
document.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (b) clicks.push(screenName + ' / ' + b.innerText.trim());
}, true);
const originalContact = contact, originalResume = resume;
contact = function() {
    screenName = 'contact';
    originalContact();
    if (mode === 'delay' || mode === 'complete') {
        main.querySelector('button').onclick = () => {
            step('<h3>Loading</h3><div aria-busy="true">Checking details...</div><button disabled>Next</button>');
            setTimeout(() => resume(false), 3500);
        };
    }
};
resume = function(done) {
    screenName = done ? 'attached' : 'resume';
    originalResume(done);
};
questions = function() {
    if (mode === 'profile') {
        screenName = 'work';
        step('<div>Work experience</div><div>Your title</div><div>Developer</div><div>Company</div>' +
             '<div>Example</div><div>Dates of employment</div><div>8 / 2025 - Present</div>' +
             '<button>Add work experience</button><button onclick="educationPage()">Next</button>');
        return;
    }
    screenName = 'years';
    step('<h3>Additional questions</h3><label for="years">Years?</label>' +
         '<input id="years" type="number" required><button onclick="proceed()">Next</button>');
    if (mode === 'replace' || mode === 'complete') {
        document.getElementById('years').oninput = () => {
            let button = main.querySelector('button');
            button.outerHTML = '<button disabled onclick="proceed()">Next</button>';
            setTimeout(() => main.querySelector('button').disabled = false, 320);
        };
    }
};
function educationPage() {
    screenName = 'school';
    step('<div>Education</div><div>School</div><div>University</div><div>Degree</div><div>Master</div>' +
         '<div>Dates attended</div><div>9 / 2024 - 11 / 2025</div>' +
         '<button>Add education</button><button onclick="last()">Next</button>');
}
function proceed() {
    if (document.getElementById('years').value !== '2') throw Error('Answer mismatch');
    if (mode === 'invalid') {
        main.insertAdjacentHTML('beforeend','<div role="alert">Invalid input</div>');
        return;
    }
    if (mode === 'stuck') return;
    if (mode === 'complete' || mode === 'groups' || mode === 'remount' || mode.startsWith('rollback')) group(1);
    else last();
}
function group(i) {
    screenName = 'group' + i;
    const title = i === 1 ? 'Use Python?' : 'Use Rust?';
    step('<h3>Additional questions</h3><p>' + title + '</p><div role="radiogroup">' +
         '<input name="lang" type="radio" id="y"><label for="y">Yes</label>' +
         '<input name="lang" type="radio" id="n"><label for="n">No</label></div>' +
         '<button onclick="nextGroup(' + i + ')">Next</button>');
    if (i === 1 && mode === 'remount') {
        document.getElementById('y').onchange = () => {
            const group = main.querySelector('[role=radiogroup]');
            group.replaceWith(group.cloneNode(true));
        };
    }
    if (i === 1 && mode.startsWith('rollback')) {
        document.getElementById('y').onchange = () => {
            let next = main.querySelector('button');
            if (mode === 'rollback-replace') {
                next.outerHTML = next.outerHTML;
                next = main.querySelector('button');
            }
            next.disabled = true;
            // 模拟服务端响应把已选答案回滚成另一个同样满足 required 的选项。
            setTimeout(() => {
                document.getElementById('n').checked = true;
                next.disabled = false;
            }, 1200);
        };
    }
}
function nextGroup(i) {
    if (mode.startsWith('rollback')) {
        main.insertAdjacentHTML('beforeend','<div role="alert">Invalid input</div>');
        return;
    }
    if (!document.getElementById(i === 1 ? 'y':'n').checked) throw Error('Radio mismatch');
    if (i === 1) group(2);
    else last();
}
function last() {
    screenName = 'months';
    if (mode === 'field-error' || mode.startsWith('repair') || mode === 'filtered') {
        step('<h3>Additional questions</h3><div><input aria-label="Expected salary" type="text" required></div>' +
             '<div id="notice"><input aria-label="Notice period" type="text" required></div>' +
             '<button onclick="summary()">Review</button>');
        if (mode === 'filtered') {
            const input = document.querySelector('#notice input');
            input.oninput = () => input.value = input.value.replace(/\D/g, '');
        }
        return;
    }
    step('<h3>Additional questions</h3><input aria-label="Months?" type="number" required>' +
         '<button onclick="summary()">Review</button>');
}
function summary() {
    if (mode === 'field-error' || mode.startsWith('repair') || mode === 'filtered') {
        const box = document.getElementById('notice');
        if (mode === 'repair-remount') {
            const old = box.querySelector('input');
            old.replaceWith(old.cloneNode(true));
        }
        const input = box.querySelector('input');
        if (main.querySelector('input').value !== '10000') throw Error('Other field changed');
        if (input.value !== '14' || mode === 'repair-rejected') {
            box.insertAdjacentHTML('beforeend','<p><span>Invalid input</span></p>');
            input.oninput = () => box.querySelector('p')?.remove();
            return;
        }
    } else if (main.querySelector('input').value !== '4') throw Error('Missing answer');
    screenName = 'review';
    step('<h3>Review your application</h3><p>Example / Engineer</p><p>Resume.pdf</p>' +
         '<button onclick="finish()">Submit application</button>');
}
function finish(){
    sends++;
    if (mode !== 'unknown') {
        screenName = 'receipt';
        step('<h3>Your application was sent</h3><p>Example / Engineer</p>');
    }
}
</script>
"""

EXPECTED = {"remount": "SUCCESS", "complete": "SUCCESS", "replace": "SUCCESS", "delay": "SUCCESS", "groups": "SUCCESS",
            "repair": "SUCCESS", "repair-rejected": "NEEDS_REVIEW",
            "repair-remount": "SUCCESS", "filtered": "SUCCESS",
            "profile": "SUCCESS", "rollback": "NEEDS_REVIEW", "rollback-replace": "NEEDS_REVIEW",
            "field-error": "NEEDS_REVIEW", "invalid": "NEEDS_REVIEW", "stuck": "NEEDS_REVIEW",
            "decline": "NEEDS_REVIEW", "unknown": "UNKNOWN"}


def run_case(driver: webdriver.Chrome, root: Path, case: str, output: Path) -> None:
    output.mkdir()
    history = JobHistory(root / "history.sqlite3")
    resume = root / "Example.pdf"
    document = Canvas(str(resume))
    document.drawString(50, 600, "Demo applicant / Offline only")
    document.save()
    job = Job("Engineer", "Example", "HK", "https://www.linkedin.com/jobs/view/42/",
              "Easy Apply", platform_specific_data={"job_id": "42"})
    history.save([job], "browser-detail")
    package = Package(job, resume, digest(resume))
    frames: list[str] = []
    messages: list[str] = []
    click = WebElement.click
    navigate = driver.get

    def capture(stage: str) -> None:
        # 只能记录本文件加载的模拟数据页，不可截图真实账号。
        assert driver.execute_script("return location.protocol") == "data:"
        screen = driver.execute_script("return screenName")
        name = f"{len(frames):02}-{stage}-{screen}.png"
        (output / name).write_bytes(driver.get_screenshot_as_png())
        frames.append(name)

    def record(element: WebElement) -> None:
        if element.tag_name != "button":
            click(element)
            return
        capture("before")
        click(element)
        capture("after")

    def report(message: str) -> None:
        messages.append(message)
        capture("checked")

    def short_wait(browser: webdriver.Chrome, seconds: float,
                   *, ignored_exceptions: tuple[type[Exception], ...] = ()) -> WebDriverWait:
        # 仅缩短故意不换页、故意丢失回执两例的超时，其他场景走真实等待。
        return WebDriverWait(browser, 3 if case in {"stuck", "unknown"} else seconds,
                             ignored_exceptions=ignored_exceptions)

    url = "data:text/html;charset=utf-8," + quote(MARKUP.replace("SCENARIO", case))
    with patch.object(driver, "get", lambda _: navigate(url)), \
            patch.object(type(driver), "current_url", new_callable=PropertyMock, return_value=job.link), \
            patch.object(WebElement, "click", record), patch("src.linkedin.review.WebDriverWait", short_wait):
        trace = ReviewTrace(report=report, confirm=lambda: case != "decline")
        if case == "profile":
            profile = {"experience_details": [dict(position="Developer", company="Example", employment_period="08/2025 - Now")],
                       "education_details": [dict(institution="University", education_level="Master",
                                                  start_date="09/2024", year_of_completion=2025, month_of_completion=11)]}
            trace.check_profile = lambda section, text: check_cards(section, text, profile)
        resolver = None
        if case.startswith("repair") or case == "filtered":
            resolver = LinkedInAnswers("Engineer", "mock", messages.append, Path("unused-test-profile"))
            resolver.profile["availability"] = {"notice_period": "Within two weeks"}
        result = review(driver, history, package, True, 1, trace=trace, resolver=resolver,
                        answers={"Years?": "2", "Months?": "4", "Use Python?": "Yes", "Use Rust?": "No",
                                 "Notice period": "Within two weeks", "Expected salary": "10000"})
        capture("end")
        actions, uploads, sends = driver.execute_script("return [clicks,uploads,sends]")
        if case.startswith("rollback"):
            assert driver.execute_script("return document.getElementById('n').checked")
    status = history.get("linkedin", "42").apply_method
    record_data = dict(case=case, result=result, history=status, uploads=uploads, sends=sends,
                       buttons=actions, frames=frames, messages=messages)
    (output / "result.json").write_text(json.dumps(record_data, ensure_ascii=False, indent=2), encoding="utf8")
    print(case, result, status, actions, trace.reason, flush=True)
    assert result == EXPECTED[case], record_data
    if case.startswith("repair"):
        assert actions.count("months / Review") == 2
        assert sum("已修正并回读" in message for message in messages) == 1
    assert len(actions) == len(set(actions)) + int(case.startswith("repair")) and uploads == 1
    if case in {"unknown", "remount", "complete", "replace", "delay", "groups", "profile", "repair", "repair-remount", "filtered"}:
        assert sends == 1 and not history.reserve("linkedin", "42", 10)
        assert status == ("UnknownSubmission" if case == "unknown" else "Applied")
    elif case.startswith("rollback"):
        assert "group1 / Next" not in actions and sends == 0 and status == "Easy Apply"
        assert "答案已变化" in trace.reason, trace.reason
    else:
        assert sends == 0 and status == "Easy Apply"
        expected_reason = {"invalid": "Invalid input", "stuck": "未识别到下一页", "decline": "未获得本次提交确认"}
        if case in {"field-error", "repair-rejected"}:
            expected_reason[case] = "Invalid input · Notice period"
            assert all(s not in trace.reason for s in ("Expected salary", "10000", "Two weeks"))
        assert expected_reason[case] in trace.reason, trace.reason
    if case == "complete":
        assert actions == ["entry / Easy Apply", "contact / Next", "resume / Upload resume",
                           "attached / Next", "years / Next", "group1 / Next", "group2 / Next",
                           "months / Review", "review / Submit application"]


def main() -> None:
    options = webdriver.ChromeOptions()
    for flag in ("--headless=new", "--disable-background-networking", "--disable-sync",
                 "--window-size=940,720", "--no-first-run", "--host-resolver-rules=MAP * ~NOTFOUND"):
        options.add_argument(flag)
    output = OUTPUT / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output.mkdir(parents=True)
    print(output, flush=True)
    cases = sys.argv[1:] or ["complete", "complete", "invalid", "field-error", "stuck", "decline", "unknown",
                             "remount", "rollback", "rollback-replace", "profile", "repair", "repair-rejected",
                             "repair-remount", "filtered"]
    with webdriver.Chrome(service=_resolve_chrome_service(), options=options) as driver:
        for i, case in enumerate(cases, 1):
            if case not in EXPECTED:
                raise ValueError("未知测试用例")
            with TemporaryDirectory(dir=output) as tmp:
                run_case(driver, Path(tmp).resolve(), case, output / f"{i:02}-{case}")


if __name__ == "__main__":
    main()
