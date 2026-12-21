"""从已核对的材料包进入 LinkedIn 站内申请，遇到未知步骤交给用户。"""
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
import json
import shutil
from tempfile import TemporaryDirectory
from pathlib import Path
from urllib.parse import urlsplit

from selenium.common.exceptions import StaleElementReferenceException, TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from src.linkedin import scraper
from src.linkedin.upload import resume_picker
from src.linkedin.resume_cache import select_saved
from src.linkedin.questions import Resolver, complete_step
from src.preparation.history import JobHistory, onsite_eligible
from src.preparation.attachments import UploadRecord, resume_name
from src.preparation.materials import check_resume, digest
from src.utils.job import Job
from src.utils.ui_ready import action_ready


@dataclass(frozen=True)
class Package:
    job: Job
    resume: Path
    checksum: str

    @classmethod
    def load(cls, folder: Path, history: JobHistory) -> "Package":
        data = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
        if not isinstance(data, dict) or data.get("platform") != "linkedin" or data.get("submitted") is not False:
            raise ValueError("需要尚未提交的 LinkedIn 材料包")
        job = history.get("linkedin", data.get("job_id"))
        if not job or not onsite_eligible(job) or data.get("apply_method") != "Easy Apply":
            raise ValueError("历史库中找不到可申请的 LinkedIn 职位，或该岗位已经提交、待核实")
        if (job.link, job.title, job.company) != (data.get("job_url"), data.get("title"), data.get("company")):
            raise ValueError("材料包与职位库记录不一致")
        files = data.get("files")
        if not isinstance(files, dict):
            raise ValueError("缺少文件校验清单")
        names = [name for name in ("Resume.pdf", "Resume.docx") if name in files]
        if len(names) != 1:
            raise ValueError("材料包必须包含唯一的简历")
        resume = folder / names[0]
        if resume.is_symlink() or digest(resume) != files[resume.name]:
            raise ValueError("简历文件与版本记录不一致")
        check_resume(resume)
        return cls(job, resume, files[resume.name])


def require_job(url: str, job: Job) -> None:
    current = urlsplit(url)
    if (current.scheme != "https" or current.netloc != "www.linkedin.com"
            or current.path.rstrip("/") != urlsplit(job.link).path.rstrip("/")):
        raise ValueError("当前页面与材料包中的 LinkedIn 职位不一致")


def submit(driver: WebDriver, history: JobHistory, job: Job, button: WebElement, limit: int,
           before_submit: Callable[[], None] | None = None) -> str:
    require_job(driver.current_url, job)
    job_id = job.get_platform_data("job_id")
    if scraper.sent_notice(driver):
        return "SKIPPED"
    if before_submit:
        before_submit()
    if not history.reserve("linkedin", job_id, limit):
        return "SKIPPED"
    try:
        button.click()
        WebDriverWait(driver, 15).until(scraper.sent_notice)
        require_job(driver.current_url, job)
    except (WebDriverException, ValueError):
        return "UNKNOWN"
    history.resolve("linkedin", job_id, sent=True)
    return "SUCCESS"


@dataclass
class ReviewTrace:
    """向工作台回报步骤和停下的具体原因，不输出字段值或浏览器异常原文。"""
    report: Callable[[str], None] = print
    stage: str = "职位页"
    reason: str = ""

    def stop(self, message: str) -> str:
        self.reason = f"LinkedIn {self.stage} · {message}"
        self.report(self.reason)
        return "NEEDS_REVIEW"


def review(driver: WebDriver, history: JobHistory, package: Package,
           allow_submit: bool, daily_limit: int, *, cache_only: bool = False,
           answers: dict[str, str] | None = None, before_submit: Callable[[], None] | None = None,
           resolver: Resolver | None = None, trace: ReviewTrace | None = None) -> str:
    """只前进已识别的步骤。审阅时必须回显经过验证的附件名。"""
    trace = trace or ReviewTrace()
    with TemporaryDirectory(prefix="resume-") as folder:
        staged = Path(folder) / resume_name(package.resume)
        try:
            return _advance(driver, history, package, allow_submit, daily_limit, staged,
                            cache_only, answers or {}, before_submit, resolver, trace)
        except TimeoutException:
            return trace.stop("等待超时，未确认页面已就绪")
        except StaleElementReferenceException:
            return trace.stop("页面刷新导致原控件失效，未重复点击")


def _verified_card(driver: WebDriver, package: Package, label: str) -> tuple | bool:
    """上传后使用新弹窗中的卡片及按钮。不能复用上传前的 DOM。"""
    try:
        step = scraper.dialog_step(driver)
        if not step or step[1] != label or not scraper.resume_step(step[0]):
            return False
        require_job(driver.current_url, package.job)
        if select_saved(driver, step[0], package.resume, package.checksum):
            return step
    except StaleElementReferenceException:
        return False
    return False


def _advance(driver: WebDriver, history: JobHistory, package: Package,
             allow_submit: bool, daily_limit: int, staged: Path, cache_only: bool,
             answers: dict[str, str], guard: Callable[[], None] | None,
             resolver: Resolver | None, trace: ReviewTrace) -> str:
    job = package.job
    driver.get(job.link)
    wait = WebDriverWait(driver, 15)
    start = wait.until(scraper.easy_apply_button)
    if not action_ready(driver, start, "Easy Apply"):
        return trace.stop("Easy Apply 不可点击")
    require_job(driver.current_url, job)
    if guard:
        guard()
    start.click()
    trace.stage = "打开 Easy Apply"
    verified_name = ""
    visited = set()
    for _ in range(8):
        dialog, label, button = wait.until(scraper.dialog_step)
        require_job(driver.current_url, job)
        key = scraper.step_key(dialog, label)
        if key in visited:
            return trace.stop("再次遇到同一步骤，未重复点击")
        visited.add(key)
        if label == "Submit application":
            trace.stage = "审阅页"
            if not verified_name or verified_name not in [line.strip() for line in dialog.text.splitlines()]:
                return trace.stop("未回显已核实的简历文件名")
            trace.report("审阅页已核实简历文件名")
            if not allow_submit:
                return trace.stop("仅预览，未提交")
            if not action_ready(driver, button, label) or scraper.needs_input(dialog):
                return trace.stop("提交按钮不可用或仍有无效字段")
            return submit(driver, history, job, button, daily_limit, guard)

        resume = scraper.resume_step(dialog)
        contact = bool(dialog.find_elements(By.CSS_SELECTOR, 'input[type="tel"]'))
        trace.stage = "简历页" if resume else ("联系方式页" if contact else "雇主问题页")
        if not complete_step(dialog, answers, resume, resolver):
            reason = "存在未识别的简历卡片或附加字段" if resume else (
                "联系方式未完整预填或包含其他字段" if contact else "题目缺少确认答案或控件无法核对")
            return trace.stop(reason)
        if resume:
            if verified_name or package.checksum != digest(package.resume):
                return trace.stop("重复简历步骤或本地文件已发生变化")
            verified_name = select_saved(driver, dialog, package.resume, package.checksum)
            if verified_name:
                trace.report(f"简历页已复用内容一致的 {verified_name}")
            else:
                if cache_only:
                    return trace.stop("没有可核验的同名简历，当前只允许缓存")
                had_rows = bool(scraper.resume_rows(dialog))
                if staged.name in dialog.text and not had_rows:
                    return trace.stop("同名简历存在但无法区分版本")
                shutil.copyfile(package.resume, staged)
                if package.checksum != digest(staged):
                    return trace.stop("简历在准备上传时发生变化")
                require_job(driver.current_url, job)
                if guard:
                    guard()
                field = scraper.resume_input(dialog)
                dynamic = field is None
                picker = resume_picker(driver, dialog, staged.suffix) if dynamic else nullcontext(field)
                with picker as target:
                    if target is None:
                        return trace.stop("未找到唯一可用的 Upload resume 文件控件")
                    require_job(driver.current_url, job)
                    if guard:
                        guard()
                    record = UploadRecord("linkedin", staged, history.path.parent / "resume_versions")
                    record.reserve()
                    trace.stage = "简历上传"
                    target.send_keys(str(staged.resolve()))
                    if not dynamic and not had_rows:
                        wait.until(lambda d: staged.name in (target.get_attribute("value") or ""))
                trace.stage = "上传后核验简历"
                if dynamic or had_rows or scraper.resume_rows(dialog):
                    dialog, label, button = wait.until(lambda d: _verified_card(d, package, label))
                trace.stage = "简历页"
                verified_name = staged.name
                trace.report("已上传并核对 " + verified_name)
        if scraper.needs_input(dialog):
            return trace.stop("页面仍有未通过校验的必填项")
        if not action_ready(driver, button, label):
            return trace.stop(f"{label} 按钮被替换或尚不可点击")
        require_job(driver.current_url, job)
        if guard:
            guard()
        previous = scraper.step_key(dialog, label)
        button.click()
        trace.stage += f"点击 {label} 后"
        wait.until(lambda d: scraper.changed_step(d, previous))
        trace.report(f"{trace.stage}已进入下一步")
    return trace.stop("已达到单份申请的步骤上限")
