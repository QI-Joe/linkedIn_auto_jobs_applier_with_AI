"""按职位核实本地材料，在页面中填写和复核纯文本求职信。"""
import json
from pathlib import Path
import re

from pypdf import PdfReader
from pypdf.errors import PyPdfError
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from src.harness.prepare import job_identity
from src.harness.screen import Profile, Verdict, decide, excerpts
from src.harness.workflow import destination
from src.jobsdb.scraper import step
from src.preparation.history import onsite_eligible
from src.preparation.materials import digest
from src.utils.job import Job


class DocumentCheck(ValueError):
    """可展示的材料问题，不包含信件原文或个人资料。"""


def require_identity(job: Job) -> None:
    key = job.get_platform_data("job_id", "")
    if (job.platform != "jobsdb" or not isinstance(key, str) or not key.isascii() or not key.isdecimal()
            or not job.description.strip() or not job.title.strip() or not job.company.strip()):
        raise DocumentCheck("缺少 JobsDB 职位身份或完整正文")


def require_recommendation(job: Job, profile: Profile, verdict: Verdict) -> None:
    """确认这是刚经过双轮核对的站内岗位，不能只看调用方传入的推荐标签。"""
    require_identity(job)
    if not onsite_eligible(job) or job.application_id:
        raise DocumentCheck("未确认 JobsDB 站内申请资格或已有申请记录")
    audit = verdict.assessment
    if (not verdict.model_called or not audit or verdict.action not in ("strong", "stretch")
            or not verdict.evidence or audit.eligibility != "clear" or audit.barrier is not None
            or audit.preference != "wanted" or audit.resume == "Chinese"
            or "粤语要求需另核对" in verdict.reason):
        raise DocumentCheck("当前岗位缺少双轮推荐证据或资格仍待核对")
    expected = decide(audit)
    if expected.action != verdict.action or expected.evidence != verdict.evidence:
        raise DocumentCheck("当前推荐与评估证据矛盾，请重新核对")
    quotes = set(excerpts(job.description).values())
    for duty in audit.duties:
        valid_fact = duty.fact is None if duty.fit == "gap" else duty.fact in profile.facts
        if not valid_fact or duty.quote not in quotes:
            raise DocumentCheck("当前评估引用的职责或来源经历无法核实")


def checked_file(folder: Path, name: str) -> Path:
    path = folder / name
    if not path.is_file() or path.is_symlink() or path.resolve().parent != folder.resolve():
        raise DocumentCheck(f"缺少或无法核实 {name}，请先为此职位生成本机草稿")
    return path


def read_record(folder: Path, name: str) -> dict:
    path = checked_file(folder, name)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise DocumentCheck(f"无法读取材料记录 {name}") from None
    if not isinstance(record, dict):
        raise DocumentCheck(f"无效的材料记录 {name}")
    return record


def job_documents(job: Job) -> tuple[Path, str]:
    require_identity(job)
    folder = destination(job)
    if not (folder / "manifest.json").exists() and (folder / "assessment.json").is_file():
        # 双轮筛选的待核对岗位没有交付清单。提示先核对原因，避免重复生成。
        raise DocumentCheck("已有评估但没有可用的 manifest.json，请先核对 assessment.json 和生成状态")
    info = read_record(folder, "manifest.json")
    screen = read_record(folder, "screen.json")
    resume = checked_file(folder, "CV.pdf")
    text = checked_file(folder, "Cover-Letter.txt")
    if info.get("status") != "draft" or info.get("submitted") is not False or info.get("letter") != "text":
        raise DocumentCheck("未找到可用的 JobsDB 文本版草稿")
    audit = screen.get("audit")
    evidence = screen.get("evidence")
    if (screen.get("action") not in ("strong", "stretch") or not isinstance(evidence, list)
            or not evidence or not isinstance(audit, dict) or audit.get("eligibility") != "clear"
            or audit.get("barrier") is not None or audit.get("preference") != "wanted"
            or audit.get("resume") == "Chinese"
            or "粤语要求需另核对" in str(screen.get("reason"))):
        raise DocumentCheck("岗位缺少推荐证据或仍待核对")
    if info.get("screen_sha256") != digest(folder / "screen.json"):
        raise DocumentCheck("筛选记录已变化，请重新核对材料")
    # 命令行单独复核可能产生更新的结论，不使用旧稿覆盖新风险。
    latest = folder / "assessment.json"
    if latest.exists() and latest.stat().st_mtime_ns >= (folder / "screen.json").stat().st_mtime_ns:
        if digest(latest) != info["screen_sha256"]:
            raise DocumentCheck("岗位已有不同的复核结果，需重新核对")
    if any(info.get(key) != value for key, value in job_identity(job).items()):
        raise DocumentCheck("职位、公司或岗位原文已变化，需要重新审阅")
    cv = info.get("cv")
    if (not isinstance(cv, dict) or cv.get("passed") is not True
            or not isinstance(cv.get("pages"), list) or len(cv["pages"]) != 2):
        raise DocumentCheck("简历未通过两页版式检查")
    files = info.get("files")
    if not isinstance(files, dict) or any(files.get(name) != digest(folder / name)
                                          for name in ("CV.pdf", "Cover-Letter.txt")):
        raise DocumentCheck("简历或求职信与核对版本不一致")
    try:
        pages = len(PdfReader(resume).pages)
        letter = text.read_bytes().decode("utf-8")
    except (PyPdfError, UnicodeError):
        raise DocumentCheck("无法读取简历或纯文本求职信") from None
    if pages != 2:
        raise DocumentCheck("实际简历页数与两页要求不符")
    if (job.company not in letter or job.title not in letter or "[[" in letter
            or re.search(r"[\x00-\x09\x0b-\x1f\ue000-\uf8ff]", letter)):
        raise DocumentCheck("求职信缺少当前公司或职位，或存在异常字符")
    return resume, letter


def single_visible(driver: WebDriver, selector: str) -> WebElement | None:
    visible = [e for e in driver.find_elements(By.CSS_SELECTOR, selector) if e.is_displayed()]
    if len(visible) > 1:
        raise DocumentCheck("有多个可见的同类材料控件，无法确认目标")
    return visible[0] if visible else None


def letter_box(driver: WebDriver) -> WebElement | None:
    # 不能选择任意 textarea，避免将信件误填入附加问题或声明。
    return single_visible(driver, 'textarea[name="coverLetter"], textarea#coverLetter, '
                          'textarea[data-testid="cover-letter-text"], [data-testid="cover-letter-write"] textarea, '
                          'textarea[data-automation="coverLetter"]')


def require_letter(driver: WebDriver, key: str, text: str) -> None:
    box = letter_box(driver)
    if step(driver, key) != "" or not box or box.get_property("value") != text:
        raise DocumentCheck("求职信被截断、回滚或页面已变化，未继续")
    if box.get_attribute("aria-invalid") == "true" or not driver.execute_script("return arguments[0].validity.valid", box):
        raise DocumentCheck("求职信文本框未通过网页校验")


def write_letter(driver: WebDriver, key: str, text: str) -> None:
    if step(driver, key) != "" or not text.strip() or "\r" in text:
        raise DocumentCheck("不是当前职位的材料页或求职信格式不符")
    box = letter_box(driver)
    if box is None:
        mode = single_visible(driver, '[data-testid="cover-letter-write"], label[for="coverLetter-write"]')
        if not mode or not mode.is_enabled() or mode.get_attribute("aria-disabled") == "true":
            raise DocumentCheck("未找到唯一的写信选项或文本框，未尝试上传信件")
        if mode.tag_name == "button" and mode.get_attribute("type") != "button":
            raise DocumentCheck("无法确认写信按钮不会提交表单")
        if mode.tag_name not in ("button", "label") and mode.get_attribute("type") != "radio":
            raise DocumentCheck("无法确认写信选项的类型")
        mode.click()
        box = WebDriverWait(driver, 5, ignored_exceptions=(StaleElementReferenceException,)).until(letter_box)
    if step(driver, key) != "" or not box.is_enabled() or box.get_attribute("readonly"):
        raise DocumentCheck("求职信文本框不可写")
    previous = box.get_property("value")
    if previous and previous != text:
        raise DocumentCheck("文本框已有不同内容，保留原文并停止")
    limit = box.get_property("maxLength")
    # 浏览器按 UTF-16 单元计长度，不能按字节或单词截断。
    if isinstance(limit, int) and limit >= 0 and len(text.encode("utf-16-le")) // 2 > limit:
        raise DocumentCheck("求职信超过文本框长度限制，未截断")
    if not previous:
        box.send_keys(text)
        driver.execute_script("arguments[0].blur()", box)
    require_letter(driver, key, text)


def review_matches(driver: WebDriver, resume: str, text: str) -> bool:
    file = single_visible(driver, '[data-testid="resume-upload"]')
    letter = single_visible(driver, '[data-testid="cover-letter-text"]')
    if not file or not letter or not resume or not text.strip():
        return False
    if single_visible(driver, '[data-testid="cover-letter-dont"], [data-testid="cover-letter-upload"]'):
        return False
    # 审阅页里的换行和署名也要核对，不能仅确认有前缀或附件图标。
    actual = letter.get_property("innerText") or ""
    return resume in file.text.splitlines() and actual.replace("\r\n", "\n") == text
