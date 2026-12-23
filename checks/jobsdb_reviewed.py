"""逐份执行已审阅的 JobsDB 岗位。仅读取指定 ID，禁止新增简历，默认停在审阅页。"""
import argparse
import json
import re
import tempfile
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from src.jobsdb.letter import base_letter
from src.preparation.attachments import letter_name
from lxml import html
from pypdf import PdfReader
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from checks.jobsdb_draft import answer_form, check_profile, open_draft
from src.jobsdb.fit import block_reason
from src.jobsdb.jobsdb_easy_applier import JobsDBEasyApplier
from src.jobsdb.preparation import parse_detail
from src.jobsdb.scraper import already_applied, detail_panel, step
from src.live_cli import init_browser
from src.preparation.history import JobHistory, DEFAULT_HISTORY, onsite_eligible
from src.utils.coverLetter import CoverLetterPDF
from src.utils.job import Job


def prepare_letter(op: CoverLetterPDF, job: Job) -> None:
    doc = base_letter(op)
    root = Path(op.out_dir)
    root.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(dir=root, prefix="job-")).resolve()
    staged = folder / "Resume.pdf"
    shutil.copyfile(op.resume_path, staged)
    op.resume_path = str(staged)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        template = Path(tmp) / "template.docx"
        doc.save(template)
        op.pdf = op.word_replace_to_pdf_win(template, {"[[company]]": job.company, "[[job_title]]": job.title},
                                           folder, Path(letter_name(job.company)).stem)
    reader = PdfReader(op.pdf)
    text = " ".join(" ".join(p.extract_text() for p in reader.pages).split())
    if len(reader.pages) != 1 or "[[" in text or job.title not in text or job.company not in text:
        raise ValueError("求职信排版或文本校验未通过")


def apply_one(bot: JobsDBEasyApplier, job_id: str, folder: Path, send: bool) -> str:
    saved = bot.history.get("jobsdb", job_id)
    if not saved or not onsite_eligible(saved) or not saved.description:
        return "INELIGIBLE"
    driver = bot.driver
    wait = WebDriverWait(driver, 30)
    driver.get(saved.link)
    wait.until(detail_panel)
    url = urlsplit(driver.current_url)
    if url.scheme != "https" or url.netloc != "hk.jobsdb.com" or url.path.rstrip("/") != f"/job/{job_id}":
        return "WRONG_PAGE"
    job = parse_detail(html.fragment_fromstring(driver.page_source, create_parent="div"), job_id)
    if not onsite_eligible(job) or (saved.title, saved.company, saved.description) != (job.title, job.company, job.description):
        return "CHANGED"
    if block_reason(job.title, job.description):
        return "HARD_FAIL"
    print(job_id, job.title, job.company)
    bot._listing_url = job.link
    bot.cache_only = True
    bot.allow_submit = False
    prepare_letter(bot.cover_letter_operator, job)
    if already_applied(wait.until(detail_panel)):
        job.apply_method = "Applied"
        bot.history.save([job], "browser-detail")
        return "ALREADY_APPLIED"
    open_draft(bot, job)
    bot.document_page_control()
    resume = Path(bot.cover_letter_operator.get_resume_path())
    letter = bot.cover_letter_operator.get_cover_letter_path()
    stage = wait.until(lambda d: step(d, job_id))
    if stage.startswith("/role-requirement"):
        from src.jobsdb.scraper import checked_continue
        location = folder / job_id
        location.mkdir()
        verify_answers = answer_form(driver, job_id, stage, location, 900)
        checked_continue(driver, job_id, stage, verify_answers)
        wait.until(lambda d: step(d, job_id) == "/profile")
    check_profile(driver, job_id, resume, letter)
    if not send:
        return "REVIEWED"
    body = " ".join(driver.find_element(By.TAG_NAME, "body").text.split())
    if job.title not in body or job.company not in body:
        return "IDENTITY_UNCONFIRMED"
    buttons = driver.find_elements(By.CSS_SELECTOR, 'button[data-testid="review-submit-application"]')
    if len(buttons) != 1 or not buttons[0].is_enabled() or not buttons[0].is_displayed():
        return "BUTTON_UNCONFIRMED"
    if buttons[0].text.replace("\u2060", "").strip().casefold() != "submit application":
        return "BUTTON_LABEL_CHANGED"
    bot.allow_submit = True
    return bot.submit_review(buttons[0])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", nargs="+", required=True)
    parser.add_argument("--submit", action="store_true")
    args = parser.parse_args()
    if len(args.ids) > 10 or len(set(args.ids)) != len(args.ids) or any(not re.fullmatch(r"[0-9]+", s) for s in args.ids):
        parser.error("需要 1–10 个互不重复的岗位 ID")
    history = JobHistory(DEFAULT_HISTORY)
    with tempfile.TemporaryDirectory(dir=history.path.parent, prefix="batch-") as tmp, init_browser() as driver:
        driver.set_page_load_timeout(45)
        home = driver.current_window_handle
        for key in args.ids:
            bot = JobsDBEasyApplier(driver, None, [], None, None, history.path)
            try:
                result = apply_one(bot, key, Path(tmp), args.submit)
            except (ValueError, WebDriverException, OSError) as exc:
                result = "FAILED"
                print(key, type(exc).__name__, str(exc)[:100] if isinstance(exc, ValueError) else "",
                      urlsplit(driver.current_url).path[:60])
            finally:
                if driver.current_window_handle != home:
                    driver.close()
                    driver.switch_to.window(home)
            stored = history.get("jobsdb", key)
            print("RESULT", key, result, stored.apply_method if stored else "not found")
            if stored and stored.apply_method == "UnknownSubmission":
                break


if __name__ == "__main__":
    main()
