"""按职位核实本地材料，在页面中填写和复核纯文本求职信。"""
from collections.abc import Callable
from hashlib import sha256
import json
from pathlib import Path
import re

from pypdf import PdfReader
from pypdf.errors import PyPdfError
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from src.harness.prepare import job_identity
from src.harness.screen import Assessment, Profile, Verdict, confirmed_target, decide, excerpts
from src.harness.workflow import destination
from src.jobsdb.scraper import step
from src.jobsdb.resume_cache import selected_id
from src.utils.interaction import before_action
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
            or not (verdict.evidence or confirmed_target(audit))
            or audit.eligibility != "clear" or audit.barrier is not None
            or audit.preference != "wanted" or audit.resume == "Chinese"):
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
            or not isinstance(audit, dict) or audit.get("eligibility") != "clear"
            or audit.get("barrier") is not None or audit.get("preference") != "wanted"
            or audit.get("resume") == "Chinese"):
        raise DocumentCheck("岗位缺少推荐证据或仍待核对")
    if not evidence:
        # 允许明确引用技术职责的跨领域申请，旧记录中单纯缺失证据仍不能通过。
        try:
            assessment = Assessment.model_validate(audit)
        except ValueError:
            raise DocumentCheck("缺少可核实的技术职责") from None
        if (screen["action"] != "stretch" or not confirmed_target(assessment)
                or assessment.technical_duty not in excerpts(job.description).values()
                or any(d.fit != "gap" or d.fact is not None for d in assessment.duties)):
            raise DocumentCheck("跨领域申请的技术职责与记录不符")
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
                          'textarea[data-automation="coverLetter"], textarea[data-testid="coverLetterTextInput"]')


def write_radio(driver: WebDriver) -> WebElement | None:
    # 站点用可见 label 包装透明的原生 radio；选中状态只读 radio 本身。
    controls = driver.find_elements(By.CSS_SELECTOR, 'input[type="radio"][data-testid="coverLetter-method-change"]')
    if len(controls) > 1:
        raise DocumentCheck("找到多个写信选项，无法确认目标")
    return controls[0] if controls else None


def require_letter(driver: WebDriver, key: str, text: str) -> None:
    box = letter_box(driver)
    if step(driver, key) != "" or not box or box.get_property("value") != text:
        raise DocumentCheck("求职信被截断、回滚或页面已变化，未继续")
    if box.get_attribute("data-testid") == "coverLetterTextInput":
        mode = write_radio(driver)
        if not mode or not mode.is_selected():
            raise DocumentCheck("页面没有选中填写求职信模式")
    if box.get_attribute("aria-invalid") == "true" or not driver.execute_script("return arguments[0].validity.valid", box):
        raise DocumentCheck("求职信文本框未通过网页校验")


def backup_letter(job: Job, previous: str) -> Path:
    """按原文摘要保留预填内容，包括站内草稿和手动修改过的版本。"""
    content = previous.encode("utf8")
    folder = destination(job) / "previous-letters"
    backup = folder / (sha256(content).hexdigest() + ".txt")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if folder.is_symlink() or backup.is_symlink():
            raise DocumentCheck("求职信备份路径异常，未覆盖")
        try:
            with backup.open("xb") as stream:
                stream.write(content)
        except FileExistsError:
            # 同一份预填信可重复出现，只有现存副本逐字相同时才能复用。
            pass
        if backup.read_bytes() != content:
            raise DocumentCheck("求职信备份与原文不一致，未覆盖")
    except OSError as exc:
        raise DocumentCheck("无法保存或读取原求职信备份，未覆盖") from exc
    return backup


def write_letter(driver: WebDriver, key: str, text: str, *, job: Job | None = None) -> Path | None:
    if step(driver, key) != "" or not text.strip() or "\r" in text:
        raise DocumentCheck("不是当前职位的材料页或求职信格式不符")
    if job is not None:
        require_identity(job)
        if job.get_platform_data("job_id") != key:
            raise DocumentCheck("求职信与当前职位编号不符，未填写")
    write_mode = write_radio(driver)
    if write_mode and not write_mode.is_selected():
        labels = driver.find_elements(By.CSS_SELECTOR, 'label[for]')
        matches = [el for el in labels if el.get_attribute("for") == write_mode.get_attribute("id")
                   and el.text.strip() == "Write a cover letter" and el.is_displayed()]
        if len(matches) != 1 or not write_mode.is_enabled():
            raise DocumentCheck("写信选项的标签无法核实")
        matches[0].click()
        WebDriverWait(driver, 5).until(letter_box)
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
    limit = box.get_property("maxLength")
    # 浏览器按 UTF-16 单元计长度，不能按字节或单词截断。
    if isinstance(limit, int) and limit >= 0 and len(text.encode("utf-16-le")) // 2 > limit:
        raise DocumentCheck("求职信超过文本框长度限制，未截断")
    previous = box.get_property("value")
    if not isinstance(previous, str):
        raise DocumentCheck("无法读取原求职信，未填写")
    backup = None
    if previous != text:
        # 目标稿已由工作台按职位和摘要核验。旧稿的开头、公司名或语言不影响替换。
        if previous:
            if job is None:
                raise DocumentCheck("缺少原求职信的备份岗位，未覆盖")
            backup = backup_letter(job, previous)
        if step(driver, key) != "" or letter_box(driver) != box or box.get_property("value") != previous:
            raise DocumentCheck("填写前页面或原求职信发生变化，未覆盖")
        if previous:
            box.send_keys(Keys.CONTROL, "a", Keys.NULL, text)
        else:
            box.send_keys(text)
        driver.execute_script("arguments[0].blur()", box)
    require_letter(driver, key, text)
    return backup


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


def summary_matches(driver: WebDriver, resume: str) -> bool:
    """简略审阅页不能单独证明信件内容，必须配合从编辑页回读的证据。"""
    file = single_visible(driver, '[data-testid="resume-upload"]')
    notice = single_visible(driver, '[data-testid="cover-letter-write"]')
    other = single_visible(driver, '[data-testid="cover-letter-dont"], [data-testid="cover-letter-upload"], '
                           '[data-testid="cover-letter-text"]')
    return bool(file and resume in file.text.splitlines() and notice and not other
                and notice.text.strip() == "You wrote a cover letter for this application")

def verify_review_editors(driver: WebDriver, key: str, identifier: str, text: str,
                          guard: Callable[[], None], resume_label: str = "Resume.pdf") -> None:
    """审阅摘要不包含正文。逐一打开编辑对话框，只读核对，取消退出。"""
    wait = WebDriverWait(driver, 12, ignored_exceptions=(StaleElementReferenceException,))
    for kind in ("cover-letter", "resume"):
        guard()
        if step(driver, key) != "/review" or not summary_matches(driver, resume_label):
            raise DocumentCheck("核对前审阅页或附件摘要已变化")
        edit = single_visible(driver, f'button[data-testid="edit-{kind}"]')
        if not edit or edit.get_attribute("type") != "button" or not edit.is_enabled():
            raise DocumentCheck("未找到唯一的材料编辑入口")
        before_action()
        edit.click()
        cancel = wait.until(lambda d: single_visible(d, 'button[data-testid="cancel-document"]'))
        # 限定在同时含保存、取消的最近容器，避免把背景里的旧材料误作新材料。
        container = cancel.find_element(By.XPATH, './ancestor::*[.//button[@data-testid="save-document"] '
                                        'and (.//textarea or .//input[@type="radio"])][1]')
        if kind == "cover-letter":
            box = wait.until(lambda _: letter_box(container))
            if box.get_property("value") != text:
                raise DocumentCheck("保存后的求职信与原文或落款不一致")
            mode = write_radio(container)
            if mode and not mode.is_selected():
                raise DocumentCheck("保存后的求职信模式已变化")
        else:
            choice = wait.until(lambda _: selected_id(container, resume_label))
            if choice != identifier:
                raise DocumentCheck("审阅页实际简历编号与原件不一致")
        guard()
        if step(driver, key) != "/review" or cancel.text.strip() != "Cancel" or not cancel.is_enabled():
            raise DocumentCheck("未找到明确的取消按钮")
        before_action()
        cancel.click()
        wait.until(lambda d: not single_visible(d, 'button[data-testid="cancel-document"]'))
    if step(driver, key) != "/review" or not summary_matches(driver, resume_label):
        raise DocumentCheck("材料核验后审阅页已变化")
