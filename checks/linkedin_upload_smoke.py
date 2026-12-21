"""离线复现 LinkedIn 联系方式 → 动态简历上传 → 问题 → 审阅，含页面重绘。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import PropertyMock, patch
from urllib.parse import quote

from pypdf import PdfWriter
from selenium import webdriver
from selenium.webdriver.common.by import By

from src.linkedin.review import Package, ReviewTrace, review
from src.linkedin.upload import resume_picker
from src.live_cli import _resolve_chrome_service
from src.preparation.history import JobHistory
from src.preparation.materials import digest
from src.utils.job import Job


PAGE = r"""
<button onclick="this.remove(); contact()">Easy Apply</button>
<main></main>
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
   setTimeout(()=>resume(true),120);
 };
 input.click();
}
function questions() {
 step('<h3>Additional questions</h3><label for="years">Years?</label><input id="years" type="number" required>'+
      '<button onclick="if(years.value===\'2\') preview()">Review</button>');
}
function preview() {
 step('<p>Resume.pdf</p><button onclick="sends++;step(\'<h3>Your application was sent</h3>\')">Submit application</button>');
}
</script>
"""


def verify(driver: webdriver.Chrome, folder: Path, confirmed: bool, *, cached: bool = False) -> None:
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
    page = PAGE.replace("resume(false)", "resume(true)") if cached else PAGE
    load = driver.get
    messages: list[str] = []
    trace = ReviewTrace(report=messages.append)
    with patch.object(driver, "get", lambda url: load("data:text/html," + quote(page))), \
            patch.object(type(driver), "current_url", new_callable=PropertyMock, return_value=job.link), \
            patch("src.linkedin.resume_cache.remote_digest", return_value=package.checksum):
        result = review(driver, history, package, True, 5, cache_only=cached,
                        answers={"Years?": "2"} if confirmed else {}, trace=trace)
    assert result == ("SUCCESS" if confirmed else "NEEDS_REVIEW"), (result, messages)
    counts = driver.execute_script("return [uploads,sends,original===HTMLInputElement.prototype.click]")
    assert counts == [int(not cached), int(confirmed), True], counts
    assert not driver.find_elements(By.CSS_SELECTOR, 'input[type=file]')
    assert len([m for m in messages if "点击 Next" in m]) == 2, messages
    if not confirmed:
        assert "雇主问题页" in trace.reason, messages
    print(result, messages)


def main() -> None:
    options = webdriver.ChromeOptions()
    for flag in ("--headless=new", "--disable-background-networking", "--disable-sync", "--no-first-run",
                 "--host-resolver-rules=MAP * ~NOTFOUND"):
        options.add_argument(flag)
    with TemporaryDirectory() as temp, webdriver.Chrome(
            service=_resolve_chrome_service(), options=options) as driver:
        for confirmed in (False, True):
            verify(driver, Path(temp) / str(confirmed), confirmed)
        verify(driver, Path(temp) / "saved", True, cached=True)
        driver.get("data:text/html," + quote(PAGE.replace("input.click();", "input.click(); input.cloneNode().click();")))
        driver.execute_script("resume(false)")
        dialog = driver.find_element(By.CSS_SELECTOR, '[data-testid="dialog"]')
        with resume_picker(driver, dialog, ".pdf") as field:
            assert field is None
        assert driver.execute_script("return original === HTMLInputElement.prototype.click && !uploads && !sends")


if __name__ == "__main__":
    main()
