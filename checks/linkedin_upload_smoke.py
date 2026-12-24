"""离线复现 LinkedIn 联系方式 → 动态简历上传 → 问题 → 审阅，含页面重绘。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import PropertyMock, patch
from urllib.parse import quote

from pypdf import PdfWriter
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webelement import WebElement

from src.linkedin.questions import complete_step
from src.linkedin.review import Package, ReviewTrace, review
from src.linkedin import scraper
from src.panel.linkedin_answers import LinkedInAnswers
from src.linkedin.upload import resume_picker
from src.live_cli import _resolve_chrome_service
from src.preparation.history import JobHistory
from src.preparation.materials import digest
from src.utils.job import Job


PAGE = r"""
<button onclick="this.remove(); contact()">Easy Apply</button>
<div role="status"></div><main></main>
<script>
const main = document.querySelector('main');
const original = HTMLInputElement.prototype.click;
let uploads = 0, sends = 0;
function step(content) { main.innerHTML = '<div data-testid="dialog">'+content+'</div>'; }
function contact() {
 step('<h3>Contact</h3><select><option>Mail</option></select><select><option>Country</option></select>' +
      '<input type="tel" required value="123"><button onclick="resume(false)">Next</button>');
}
function resume(uploaded) {
 let rows = '<div><p>old.pdf</p><input name="cv" type="radio" '+(uploaded?'':'checked')+'></div>';
 if (uploaded) rows += '<div><p>Resume.pdf</p><input name="cv" type="radio" checked></div>';
 step('<h3>Resume</h3>'+rows+'<button onclick="file()">Upload resume</button>'+
      '<button onclick="questions()" '+(uploaded?'':'disabled')+'>Next</button>');
}
function file() {
 const input = document.createElement('input');
 input.type = 'file';
 input.accept = 'application/pdf';
 input.onchange = () => {
   if (input.files[0].name !== 'Resume.pdf') throw Error('bad name');
   uploads++;
   document.querySelector('[role=status]').textContent='Resume uploaded successfully';
   setTimeout(()=>resume(true),120);
 };
 input.click();
}
function questions() {
 step('<h3>Additional questions</h3><p id="titleA">Years?</p><input aria-labelledby="titleA" id="years" type="number" required>'+
      '<button onclick="if(years.value===\'2\') second()">Next</button>');
}
function second() {
 step('<h3>Additional questions</h3><input aria-label="Months?" id="months" type="number" required>'+
      '<button onclick="if(months.value===\'4\') preview()">Review</button>');
}
function preview() {
 step('<p>Resume.pdf</p><button onclick="sends++;step(\'<h3>Your application was sent</h3>\')">Submit application</button>');
}
</script>
"""


def verify(driver: webdriver.Chrome, folder: Path, confirmed: bool, *, cached: bool = False,
           single: bool = False) -> None:
    folder.mkdir()
    history = JobHistory(folder / "history.sqlite3")
    source = folder / "Example.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=500)
    writer.write(source)
    job = Job("Engineer", "Example", "HK", "https://www.linkedin.com/jobs/view/42/",
              "Easy Apply", platform_specific_data={"job_id": "42"})
    history.save([job], "browser-detail")
    package = Package(job, source, digest(source))
    page = PAGE
    if single:
        # 同一张临时卡片可直接提交；确认期间若被替换，即使仍叫 Resume.pdf 也不能继续。
        page = page.replace("this.remove(); contact()", "this.remove(); resume(false)")
        page = page.replace('onclick="questions()"', 'onclick="finishNow()"')
        page = page.replace(">Next</button>", ">Submit application</button>")
        page = page.replace("</script>", "function finishNow(){sends++; step('<h3>Your application was sent</h3>')}</script>")
    if cached:
        page = page.replace("resume(false)", "resume(true)").replace(
            "<p>Resume.pdf</p><input", '<p>Resume.pdf</p><a href="/ambry/demo">Download</a><input')
    load = driver.get
    messages: list[str] = []
    def confirm() -> bool:
        if single and not confirmed:
            driver.execute_script("const e = document.querySelector('input:checked').parentElement;"
                                  "e.replaceWith(e.cloneNode(true))")
        return True

    trace = ReviewTrace(report=messages.append, confirm=confirm)
    with patch.object(driver, "get", lambda url: load("data:text/html," + quote(page))), \
            patch.object(type(driver), "current_url", new_callable=PropertyMock, return_value=job.link), \
            patch("src.linkedin.resume_cache.remote_digest", return_value=package.checksum) as download:
        result = review(driver, history, package, True, 5, cache_only=cached,
                        answers={"Years?": "2", "Months?": "4"} if confirmed else {}, trace=trace)
        assert download.call_count == int(cached)
    assert result == ("SUCCESS" if confirmed else "NEEDS_REVIEW"), (result, messages)
    counts = driver.execute_script("return [uploads,sends,original===HTMLInputElement.prototype.click]")
    assert counts == [int(not cached), int(confirmed), True], counts
    assert not driver.find_elements(By.CSS_SELECTOR, 'input[type=file]')
    if single:
        assert confirmed or "审阅页有变化" in trace.reason, messages
        return
    assert len([m for m in messages if "点击 Next" in m]) == 2 + int(confirmed), messages
    if not confirmed:
        assert "雇主问题页" in trace.reason, messages
    print(result, messages)


def verify_persistent_cache(driver: webdriver.Chrome, folder: Path) -> None:
    """首次保存后重开岗位，第二次只读缓存。模拟同名简历切换时整个卡片被替换。"""
    from src.linkedin.resume_cache import SETTINGS

    folder.mkdir()
    history = JobHistory(folder / "history.sqlite3")
    source = folder / "Agent.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=500)
    writer.write(source)
    job = Job("Engineer", "Example", "HK", "https://www.linkedin.com/jobs/view/43/",
              "Easy Apply", platform_specific_data={"job_id": "43"})
    history.save([job], "browser-detail")
    package = Package(job, source, digest(source))
    stored = "<button><span>Show options for Resume.pdf</span></button>"
    settings = (stored + '<label role="button" for="resume">Upload resume</label>'
                + '<input hidden id="resume" type="file" accept="application/pdf" '
                + """onchange="this.insertAdjacentHTML('afterend','""" + stored + """')">""")
    old = '<div><p>Resume.pdf</p><a href="/ambry/old">Download</a><input name="cv" type="radio" checked></div>'
    new = ('<div><p>Resume.pdf</p><a href="/ambry/new">Download</a><input name="cv" type="radio" '
           'onchange="this.replaceWith(this.cloneNode(true))"></div>')
    load = driver.get
    visits = []

    def navigate(url: str) -> None:
        visits.append(url)
        if url == SETTINGS:
            load("data:text/html," + quote(settings))
            return
        cards = old + (new if SETTINGS in visits else "")
        content = PAGE[:PAGE.index("function resume(uploaded)")] + """
          function resume(){step('<h3>Resume</h3>'+""" + repr(cards) + """+
             '<button>Upload resume</button><button onclick="preview()">Review</button>');}
        """ + PAGE[PAGE.index("function preview()"):]
        load("data:text/html," + quote("<title>Engineer</title>" + content))

    def refresh() -> None:
        assert driver.find_element(By.CSS_SELECTOR, 'input[type=file]').get_attribute("value").endswith("Resume.pdf")
        load("data:text/html," + quote(stored * 2))

    def remote(browser: webdriver.Chrome, row: WebElement) -> str:
        return package.checksum if "new" in row.find_element(By.TAG_NAME, "a").get_attribute("href") else "old"

    messages: list[str] = []
    trace = ReviewTrace(report=messages.append, confirm=lambda: True, persist_resume=True)
    with patch.object(driver, "get", navigate), patch.object(driver, "refresh", refresh), \
            patch.object(type(driver), "current_url", new_callable=PropertyMock, side_effect=lambda: visits[-1]), \
            patch("src.linkedin.resume_cache.remote_digest", side_effect=remote):
        result = review(driver, history, package, True, 5, trace=trace)
        assert result == "SUCCESS", (result, messages)
        assert visits == [job.link, SETTINGS, job.link]
        assert driver.execute_script("return [uploads,sends]") == [0, 1]


def verify_additional_fields(driver: webdriver.Chrome, root: Path) -> None:
    markup = r"""
    <section role="dialog"><h3>Additional Questions</h3>
    <label for="expected">Would you indicate your expected monthly salary?*</label>
    <input id="expected" type="text" required>
    <label for="current">Would you please indicate your current monthly salary*</label>
    <input id="current" type="text" required>
    <p id="story">Describe a project</p><textarea required aria-labelledby="story"></textarea>
    <button onclick="if(!/^\d+$/.test(current.value)) err.innerText='Invalid input'">Review</button>
    <div id="err"></div></section>"""
    driver.get("data:text/html," + quote(markup))
    box, label, button = scraper.dialog_step(driver)
    resolver = LinkedInAnswers("Engineer", "deepseek", print, root / "absent.json")
    resolver.preferences = dict(currency="HKD", expected_monthly_salary=31000, current_monthly_salary=19000)
    assert complete_step(box, {"Describe a project": "Built a data pipeline."}, False, resolver)
    fields = box.find_elements(By.CSS_SELECTOR, "input,textarea")
    assert [f.get_attribute("value") for f in fields] == ["31000", "19000", "Built a data pipeline."]
    # 逐键输入时站点可能每隔几十个字符吞掉一个。长文本需单次插入，并保留完整的段落。
    from src.linkedin.questions import Question
    driver.execute_script("""
        const box=arguments[0];
        box.addEventListener('beforeinput', e => {
            if(e.data && e.data.length === 1) e.preventDefault();
        });
    """, fields[2])
    letter = "Dear team,\n\n" + "I built an example service. " * 32 + "\n\nBest regards"
    question = Question("Cover letter", "textarea", fields[2], [], [])
    # Chrome 可为一次多段插入派发多次 input，以实际浏览器命令次数和全文回读为准。
    with patch.object(driver, "execute_cdp_cmd", wraps=driver.execute_cdp_cmd) as command:
        assert question.write(letter) and question.matches(letter)
        command.assert_called_once_with("Input.insertText", {"text": letter})
    fields[1].clear()
    fields[1].send_keys("Prefer not to say")
    previous = scraper.step_key(box, label)
    button.click()
    try:
        scraper.changed_step(driver, previous)
    except scraper.InvalidAnswer:
        assert scraper.needs_input(box)
    else:
        raise AssertionError("LinkedIn numeric rejection missed")

    choices = """
    <div role="dialog"><div role="radiogroup" aria-label="Used Python?">
    <label><input type="radio" name="tech">Yes</label><label><input type="radio" name="tech">No</label></div>
    <fieldset><legend>Tools?</legend><label><input type="checkbox">Git</label>
    <label><input type="checkbox">SQL</label></fieldset></div>"""
    driver.get("data:text/html," + quote(choices))
    group = driver.find_element(By.CSS_SELECTOR, '[role=dialog]')
    assert complete_step(group, {"Used Python?": "Yes"}, False, lambda *args: ["Git", "SQL"])
    assert len(group.find_elements(By.CSS_SELECTOR, "input:checked")) == 3
    follow = '<main><label><input type="checkbox" checked>Follow Example to stay up to date with their page</label></main>'
    driver.get("data:text/html," + quote(follow))
    main = driver.find_element(By.TAG_NAME, "main")
    assert not scraper.skip_follow(main, "Other")
    assert scraper.skip_follow(main, "Example")
    assert not main.find_elements(By.CSS_SELECTOR, "input:checked")
    # 固定页脚可能盖住标签。原生复选框应只切换一次，且不会误触其他按钮。
    overlay = """<main><input type="checkbox" checked id="follow" onchange="window.toggles++">
      <label for="follow">Follow Example to stay up to date with their page</label>
      <div style="position:fixed;inset:0" onclick="window.wrong=true"></div>
      <script>window.toggles=0</script></main>"""
    driver.get("data:text/html," + quote(overlay))
    panel = driver.find_element(By.TAG_NAME, "main")
    assert scraper.skip_follow(panel, "Example")
    assert driver.execute_script("return toggles===1 && !window.wrong")


def verify_mixed_forms(driver: webdriver.Chrome) -> None:
    def page(content: str) -> webdriver.remote.webelement.WebElement:
        driver.get("data:text/html;charset=utf-8," + quote('<div role="dialog">' + content + '</div>'))
        return driver.find_element(By.CSS_SELECTOR, '[role=dialog]')

    contact = """<input aria-label="First name" required value="A"><input aria-label="Last name" required value="B">
    <input aria-label="Middle name"><input type="tel" required value="123">"""
    assert complete_step(page(contact), {}, False)
    assert not complete_step(page(contact.replace('value="A"', 'value=""')), {}, False)
    assert not complete_step(page(contact + '<input aria-label="Other question" required>'), {}, False)
    history = []
    answerer = LinkedInAnswers("Engineer", "deepseek", lambda msg: None, Path("absent"),
                               audit=lambda spec, outcome: history.append((spec, outcome)))
    answerer.preferences = {"name": {"family": "李", "given": "小明"}}
    form = page(contact + '<input aria-label="Website (optional)" type="url">')
    assert complete_step(form, {}, False, answerer)
    assert [f.get_attribute("value") for f in form.find_elements(By.TAG_NAME, "input")] == [
        "小明", "李", "", "123", ""]
    assert len(history) == 3 and history[-1][1] == "选填留空"
    assert complete_step(page('<input aria-label="Website (optional)">'), {}, False, answerer)
    assert not complete_step(page('<input aria-label="Website (optional)" required>'), {}, False, answerer)
    assert not complete_step(page('<input aria-label="Website (optional)" value="old">'), {}, False, answerer)
    assert not complete_step(page('<input aria-label="Website*" aria-required="false">'), {}, False, answerer)
    assert complete_step(page('<input aria-label="Website" aria-required="false">'), {}, False, answerer)
    assert not complete_step(page('<input aria-label="Expected monthly salary" required>'),
                             {"Expected monthly salary":"HK$1000"}, False)
    assert not complete_step(page('<input type="number" aria-label="Years?" min="0" max="5">'),
                             {"Years?":"7"}, False)
    assert complete_step(page('<fieldset aria-required="false"><legend>Other?</legend>'
                              '<label><input type="radio">Yes</label><label><input type="radio">No</label>'
                              '</fieldset>'), {}, False)
    assert not complete_step(page('<div role="combobox"></div>'), {}, False)
    radio = """<div><p>Authorized?*</p><fieldset role="radiogroup">
        <input aria-label="Authorized?" name="a" type="radio" id="y" checked><label for="y"><span>Yes</span></label>
        <input aria-label="Authorized?" name="a" type="radio" id="n"><label for="n"><span>No</span></label>
        </fieldset></div>"""
    second = radio.replace("Authorized?", "Fluent?").replace('name="a"', 'name="b"').replace(
        '"y"', '"yy"').replace('"n"', '"nn"').replace(" checked", "")
    dropdown = """<label for="l">Level*</label><select id="l" onchange="window.edited=true">
        <option selected>Native</option><option>Basic</option></select>"""
    box = page(dropdown + radio + second)
    values = {"Level": "Native", "Authorized?": "Yes", "Fluent?": "No"}
    assert complete_step(box, values, False)
    assert not driver.execute_script("return window.edited")
    assert box.find_element(By.ID, "nn").is_selected()
    assert complete_step(box, {**values, "Authorized?": "No"}, False)
    assert box.find_element(By.ID, "n").is_selected()
    assert not complete_step(page(radio.replace("Authorized?*", "Different?*")), values, False)
    # 真实页面里 input 与空 label 在子容器内，可见文字属于外层的独立选项行。
    separate = """<p>Authorized?*</p><fieldset>
    <div><div><input type="radio" aria-label="Authorized?" name="x" id="a"><label for="a"></label></div><p>Yes</p></div>
    <div><div><input type="radio" aria-label="Authorized?" name="x" id="b"><label for="b"></label></div><p>No</p></div>
    </fieldset>"""
    box = page(separate)
    assert complete_step(box, values, False)
    assert box.find_element(By.ID, "a").is_selected()
    assert not complete_step(page(separate.replace("<p>No</p>", "")), values, False)
    multi = """<div><p>Select up to 2 tools*</p><fieldset><label><input type="checkbox" checked>Git</label>
      <label><input type="checkbox">SQL</label><label><input type="checkbox">C++</label></fieldset></div>"""
    box = page(multi)
    assert not complete_step(box, {}, False, lambda *args: ["Git", "SQL", "C++"])
    assert complete_step(box, {}, False, lambda *args: ["SQL", "C++"])
    assert [c.is_selected() for c in box.find_elements(By.TAG_NAME, "input")] == [False, True, True]
    box = page('<input aria-label="Years?" type="text" value="2" maxlength="2" oninput="window.edited=true">')
    assert complete_step(box, {"Years?": "2"}, False)
    assert not driver.execute_script("return window.edited")
    assert not complete_step(box, {"Years?": "ab"}, False)
    # 受控输入框在 clear 引发 change 时会恢复旧值，不能把新年数追加到旧值。
    controlled = page("""<input aria-label="Years?" type="text" value="1" maxlength="2"
        onchange="if(!this.value) this.value='1'">""")
    assert complete_step(controlled, {"Years?": "4"}, False)
    assert controlled.find_element(By.TAG_NAME, "input").get_attribute("value") == "4"


def verify_receipts(driver: webdriver.Chrome) -> None:
    from src.linkedin.scraper import dismiss_receipt, sent_notice

    def page(markup: str) -> None:
        driver.get("data:text/html," + quote("<script>window.clicks=0</script>" + markup))

    page('<main><p>Application submitted</p></main>')
    assert sent_notice(driver)
    page('<main><p>About the job</p><p>Application submitted</p></main>')
    assert not sent_notice(driver)
    page('<div role="dialog"><p>Application sent</p><button onclick="this.parentElement.remove()">Done</button></div>')
    assert sent_notice(driver)
    assert "已关闭" in dismiss_receipt(driver)
    receipt = '<h3>Your application was sent to Example!</h3>'
    button = '<button onclick="clicks++" aria-label="Dismiss"></button>'
    page('<div role="dialog">' + button + '</div><h3 hidden>Your application was sent</h3>')
    assert not sent_notice(driver)
    assert "未见" in dismiss_receipt(driver)
    assert driver.execute_script("return clicks") == 0
    page('<div role="dialog">' + receipt + button + button + '</div>')
    assert "不唯一" in dismiss_receipt(driver)
    assert driver.execute_script("return clicks") == 0
    page('<div role="dialog">' + receipt + button + '</div>')
    assert "未确认" in dismiss_receipt(driver)
    assert driver.execute_script("return clicks") == 1
    page('<div role="dialog">' + receipt +
         '<button onclick="this.parentElement.remove()">Done</button></div>')
    assert "已关闭" in dismiss_receipt(driver)
    assert not sent_notice(driver)


def main() -> None:
    options = webdriver.ChromeOptions()
    for flag in ("--headless=new", "--disable-background-networking", "--disable-sync", "--no-first-run",
                 "--host-resolver-rules=MAP * ~NOTFOUND"):
        options.add_argument(flag)
    with TemporaryDirectory() as temp, webdriver.Chrome(
            service=_resolve_chrome_service(), options=options) as driver:
        verify_persistent_cache(driver, Path(temp) / "persist")
        verify_receipts(driver)
        verify_mixed_forms(driver)
        verify_additional_fields(driver, Path(temp))
        for confirmed in (False, True):
            verify(driver, Path(temp) / str(confirmed), confirmed)
            verify(driver, Path(temp) / ("single-" + str(confirmed)), confirmed, single=True)
        verify(driver, Path(temp) / "saved", True, cached=True)
        driver.get("data:text/html," + quote(PAGE.replace("input.click();", "input.click(); input.cloneNode().click();")))
        driver.execute_script("resume(false)")
        dialog = driver.find_element(By.CSS_SELECTOR, '[data-testid="dialog"]')
        with resume_picker(driver, dialog, ".pdf") as field:
            assert field is None
        assert driver.execute_script("return original === HTMLInputElement.prototype.click && !uploads && !sends")


if __name__ == "__main__":
    main()
