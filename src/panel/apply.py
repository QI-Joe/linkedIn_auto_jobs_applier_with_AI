"""JobsDB 使用按职位核对的材料，两个站点在提交前均检查停止信号和职位时效。"""
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from lxml import html
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support.ui import WebDriverWait

from src.jobsdb.draft import advance_profile, fill_confirmed, open_draft
from src.jobsdb.jobsdb_easy_applier import JobsDBEasyApplier
from src.jobsdb.preparation import fill_questions
from src.jobsdb.resume_cache import selected_id
from src.jobsdb.scraper import checked_continue, step
from src.jobsdb.text_application import DocumentCheck, job_documents, require_letter, review_matches, write_letter
from src.linkedin.questions import load_answers
from src.linkedin.field_spec import FieldSpec
from src.linkedin.scraper import dismiss_receipt
from src.linkedin.review import Package, ReviewTrace, review
from src.panel import browser
from src.panel.config import DAILY_LIMIT
from src.panel.documents import resume_source
from src.panel.answers import supported_answer
from src.panel.profile_answers import load_profile, profile_answer
from src.panel.linkedin_answers import LinkedInAnswers
from src.panel.runner import Pause, Stopped, Task
from src.preparation.history import JobHistory, onsite_eligible
from src.preparation.materials import digest
from src.utils.job import Job
from src.utils.ui_ready import action_ready


@dataclass(frozen=True)
class Review:
    reason: str
    retryable: bool = False


def missing_questions(questions: list[dict], answers: dict) -> Review | None:
    """只展示未确认的题干，不写入已选答案、表单值或联系方式。"""
    if not questions:
        return Review("未识别雇主问题，请核对表单")
    missing = []
    for index, question in enumerate(questions, 1):
        label = question["question"]
        if not label or label not in answers:
            title = " ".join(label.split())[:160] if label else f"第 {index} 题未识别"
            missing.append(title)
    return Review("雇主问题待确认 · " + " / ".join(missing)) if missing else None


def jobsdb(driver: WebDriver, db: JobHistory, job: Job, guard: Callable[[], None],
          task: Task, choice: str) -> str | Review:
    key = job.get_platform_data("job_id")
    # 缺少本岗位的材料时，不进入站内申请，也不借用其他职位的附件。
    if choice == "Chinese":
        return Review("岗位要求中文材料，当前仅支持英文定制草稿")
    source, letter = job_documents(job)
    # 生成期间站点可能更新了描述、切换职位或标为已投。只重读当前页，不刷新或点击。
    guard()
    browser.inspect_page(driver, "jobsdb")
    current = browser.read_detail(driver, job, job.link)
    if not current or not onsite_eligible(current) or current.description != job.description:
        return Review("生成材料后职位原文或申请状态发生变化，未打开申请表")
    prior = db.get("jobsdb", key)
    if prior and prior.apply_method in ("Applied", "UnknownSubmission"):
        return Review("生成期间出现提交记录，请核对回执")
    version = digest(source)
    letter_version = sha256(letter.encode("utf-8")).hexdigest()
    task.attachment(job, choice, f"已核对 CV.pdf SHA256={version} · Cover-Letter.txt SHA256={letter_version}")
    bot = JobsDBEasyApplier(driver, None, [], None, None, db.path)
    bot.daily_limit = DAILY_LIMIT
    bot.cache_only = False  # 每个内容版本只允许首次上传，失败保留占位。
    bot._listing_url = job.link
    guard()
    open_draft(bot, job)
    task.preview.capture(driver, f"{key} · 申请材料")
    with TemporaryDirectory(dir=db.path.parent) as tmp:
        # 保留原始文件供审计，对外只使用中性文件名。
        staged = Path(tmp).resolve() / "Resume.pdf"
        copyfile(source, staged)
        if digest(staged) != version:
            raise DocumentCheck("准备期间本机简历内容变化")
        guard()
        identifier = bot.stage_text_resume(staged)
        write_letter(driver, key, letter)

        def verify_materials() -> None:
            if selected_id(driver, staged.name) != identifier:
                raise DocumentCheck("文本框填写后所选简历版本发生变化")
            require_letter(driver, key, letter)
            task.preview.capture(driver, f"{key} · 求职信全文已回读")
            guard()

        checked_continue(driver, key, "", verify_materials)
    task.attachment(job, choice, "已核对简历编号和求职信文本框全文")
    wait = WebDriverWait(driver, 25)
    stage = wait.until(lambda d: step(d, key))
    guard()
    if stage.startswith("/role-requirement"):
        task.preview.capture(driver, f"{key} · 雇主问题")
        path = Path("env/panel_answers.json")
        answers = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
        form = wait.until(lambda d: d.find_element(By.TAG_NAME, "form"))
        questions = fill_questions(html.fromstring(form.get_attribute("outerHTML")), {})
        profile = load_profile()
        for item in questions:
            label = item["question"]
            if label and label not in answers:
                value = profile_answer(profile, label, item["options"], item["type"])
                if not value and Path("env/plain_text_resume.yaml").is_file():
                    value = supported_answer(label, item["options"], item["type"])
                if value:
                    answers[label] = value
                    task.note(f"{key} · 已按履历匹配 · {label[:150]}")
        pending = missing_questions(questions, answers)
        if pending:
            return pending
        verify_answers = fill_confirmed(driver, key, stage, form, questions, answers)
        checked_continue(driver, key, stage, verify_answers)
    guard()
    advance_profile(driver, key)
    task.preview.capture(driver, f"{key} · 审阅页")
    if not review_matches(driver, "Resume.pdf", letter):
        return Review("审阅页未完整回显求职信或简历，未提交")
    controls = 'input[type=checkbox], [role=checkbox], [required], [aria-required=true], [role=dialog]'
    if any(e.is_displayed() for e in driver.find_elements(By.CSS_SELECTOR, controls)):
        return Review("审阅页仍有待核对的控件或声明，未提交")
    # 信件开头本身就有公司和职位，只能以信件之外的页面信息核实身份。
    body = " ".join(driver.find_element(By.TAG_NAME, "body").text.split())
    body = body.replace(" ".join(letter.split()), "")
    buttons = driver.find_elements(By.CSS_SELECTOR, 'button[data-testid="review-submit-application"]')
    if job.title not in body or job.company not in body or len(buttons) != 1:
        return "NEEDS_REVIEW"
    button = buttons[0]
    if not action_ready(driver, button, "Submit application"):
        return "NEEDS_REVIEW"
    task.attachment(job, choice, "审阅页已核对 Resume.pdf 和求职信全文")
    bot.allow_submit = True
    return bot.submit_review(button, before_submit=guard, letter_text=letter)


def linkedin(driver: WebDriver, db: JobHistory, job: Job, guard: Callable[[], None],
             task: Task, choice: str) -> str | Review:
    resume = resume_source(choice)
    task.attachment(job, choice, "LinkedIn · 已选本地简历，等待站内核验")
    package = Package(job, resume, digest(resume))
    key = job.get_platform_data("job_id")
    path = Path("env/linkedin") / f"{key}.json"
    answers = load_answers(path if path.exists() else None, key)
    guard()

    def report(message: str) -> None:
        task.attachment(job, choice, message)
        if "已进入下一步" not in message:
            task.preview.capture(driver, f"{key} · {message}")

    def confirm() -> bool:
        def refresh() -> None:
            guard()
            task.preview.capture(driver, f"{key} · 审阅页，等待确认")
        return task.confirm_submission(job, choice, refresh)

    trace = ReviewTrace(report=report, confirm=confirm, verify_retry=task.retry_id == key)

    def audit(spec: FieldSpec, outcome: str) -> None:
        # 只记录雇主题目和约束，不落盘原始答案、联系方式或模型上下文。
        if task.audit_path:
            record = dict(job_id=key, outcome=outcome, **spec.payload())
            try:
                with task.audit_path.with_suffix(".questions.jsonl").open("a", encoding="utf8") as file:
                    file.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError:
                task.note(f"{key} · 未能写入题目记录", "warn")

    resolver = LinkedInAnswers(job.title, task.plan.model, lambda msg: task.note(f"{key} · {msg}"), audit=audit)
    result = review(driver, db, package, True, DAILY_LIMIT, cache_only=task.retry_id == key, answers=answers,
                    before_submit=guard, resolver=resolver, trace=trace)
    return Review(trace.reason, trace.retryable) if result == "NEEDS_REVIEW" else result


def send(driver: WebDriver, db: JobHistory, job: Job, guard: Callable[[], None],
          task: Task, choice: str) -> str | Review:
    home = driver.current_window_handle
    try:
        guard()
        submit = jobsdb if job.platform == "jobsdb" else linkedin
        result = submit(driver, db, job, guard, task, choice)
        if result == "SUCCESS":
            task.attachment(job, choice, "已收到平台提交成功回执")
    except Exception:
        # 点击后驱动可能中断。占位记录优先于其他错误，避免重复投递。
        current = db.get(job.platform, job.get_platform_data("job_id"))
        if current and current.apply_method == "UnknownSubmission":
            raise Pause(f"职位 {job.get_platform_data('job_id')} 提交结果未知，已锁定，请先核对回执") from None
        raise
    if result == "UNKNOWN":
        raise Pause(f"职位 {job.get_platform_data('job_id')} 提交结果未知，已锁定，请先核对回执")
    # 已入库的成功回执优先于清理错误。停止信号在下一个岗位前继续生效。
    try:
        if job.platform == "linkedin" and result == "SUCCESS":
            task.preview.capture(driver, "LinkedIn · 已收到成功回执")
            task.attachment(job, choice, dismiss_receipt(driver))
        if driver.current_window_handle != home:
            driver.close()
            driver.switch_to.window(home)
    except (WebDriverException, Stopped):
        if result != "SUCCESS":
            raise
        task.note(f"{job.get_platform_data('job_id')} · 已提交，未确认窗口关闭，不重复投递", "warn")
    return result
