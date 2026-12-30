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
from src.jobsdb.resume_cache import selected_id, resume_rows
from src.jobsdb.scraper import checked_continue, step
from src.harness.application import job_documents, ensure_materials
from src.linkedin.profile_cards import check_cards
from src.jobsdb.text_application import DocumentCheck, require_letter, review_matches, write_letter, summary_matches, single_visible, verify_review_editors
from src.linkedin.questions import load_answers
from src.linkedin.field_spec import FieldSpec
from src.linkedin.scraper import dismiss_receipt
from src.linkedin.review import Package, ReviewTrace, review
from src.panel import browser
from src.panel.config import DAILY_LIMIT
from src.panel.answer_trace import Trace, file_trace
from src.panel.documents import resume_source
from src.panel.profile_answers import jobsdb_answers
from src.panel.linkedin_answers import LinkedInAnswers
from src.panel.runner import Pause, Stopped, Task
from src.preparation.history import JobHistory, onsite_eligible
from src.preparation.attachments import UploadRecord
from src.preparation.materials import digest
from src.utils.job import Job
from src.utils.ui_ready import action_ready


@dataclass(frozen=True)
class Review:
    reason: str
    retryable: bool = False


def answer_logger(task: Task, platform: str, key: str) -> Trace:
    from src.harness.router import FLASH
    model = FLASH if task.plan.model == "harness" else task.plan.model
    save = file_trace(task.id, platform, key, model)

    def record(event: dict) -> None:
        save(event)
        if event.get("status") == "needs_confirmation":
            task.note(f"{key} · 答题未解决 · {event['reason']} · log/answer-traces/{task.id}.jsonl", "warn")

    return record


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
    source, letter = job_documents(job, choice)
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
    task.attachment(job, choice, f"已核对原版 {source.name} SHA256={version} · Cover-Letter.txt SHA256={letter_version}")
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
        selected = resume_rows(driver, None).get(identifier)
        if not selected or not selected[1].is_selected():
            raise DocumentCheck("无法回读已选中的站内简历")
        resume_label = selected[0].text.strip()
        guard()
        backup = write_letter(driver, key, letter, job=job)
        if backup:
            task.attachment(job, choice, f"已备份预填求职信并替换，全文回读一致 · previous-letters/{backup.name}")

        def verify_materials() -> None:
            if selected_id(driver, resume_label) != identifier:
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
        form = wait.until(lambda d: d.find_element(By.TAG_NAME, "form"))
        questions = fill_questions(html.fromstring(form.get_attribute("outerHTML")), {})

        def ask(instruction: str, payload: dict) -> str:
            from src.harness.router import FLASH, Router
            guard()
            task.note(f"{key} · 使用 OpenRouter · DeepSeek Flash 回答雇主问题")
            # 纠错与重试在答题循环中计数，避免底层重复请求遗漏逐轮日志。
            result = Router().ask("employer_answer", instruction, payload, model=FLASH, tokens=640)
            return json.dumps(result, ensure_ascii=False)

        def report(label: str, source: str) -> None:
            task.attachment(job, choice, f"雇主问题 · {source} · {label[:140]}")

        answers = jobsdb_answers(questions, ask=ask if task.plan.model == "harness" else None,
                                 role=job.title, description=job.description, report=report,
                                 trace=answer_logger(task, "jobsdb", key))
        pending = missing_questions(questions, answers)
        if pending:
            return pending
        verify_answers = fill_confirmed(driver, key, stage, form, questions, answers)
        checked_continue(driver, key, stage, verify_answers)
        wait.until(lambda d: step(d, key) != stage)
    guard()
    if step(driver, key) != "/review":
        advance_profile(driver, key)
    wait.until(lambda d: single_visible(d, '[data-testid="resume-upload"]'))
    task.preview.capture(driver, f"{key} · 审阅页")
    reread = False
    if not review_matches(driver, resume_label, letter):
        if not summary_matches(driver, resume_label):
            return Review("审阅页未完整回显求职信或简历，未提交")
        verify_review_editors(driver, key, identifier, letter, guard, resume_label)
        task.attachment(job, choice, "已从审阅对话框复核保存后的简历编号和求职信全文")
        reread = True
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
    task.attachment(job, choice, "审阅页已核对站内简历和求职信全文")
    bot.allow_submit = True
    return bot.submit_review(button, before_submit=guard, letter_text=letter, reread=reread, resume_label=resume_label)


def linkedin(driver: WebDriver, db: JobHistory, job: Job, guard: Callable[[], None],
             task: Task, choice: str) -> str | Review:
    if choice not in {"Agent", "AI", "Software"}:
        return Review("LinkedIn 仅使用 Agent、AI、Software 三版，未上传其他简历")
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
        # 仅替代本批次的人工确认。review 仍在确认前后核验表单，提交时复查额度和去重。
        if getattr(task.plan, "auto_confirm", False) is True:
            guard()
            decision = task.scores.get(key)
            if (task.plan.platform != "linkedin" or task.plan.submit is not True
                    or task.state != "running" or task.complete() or key in task.seen
                    or not decision or not decision.passed or decision.resume != choice):
                task.attachment(job, choice, "自动确认未通过 · 请核对任务状态、目标和本岗筛选结果")
                return False
            task.attachment(job, choice, "本批次已授权程序确认，等待提交前复核")
            return True

        def refresh() -> None:
            guard()
            task.preview.capture(driver, f"{key} · 审阅页，等待确认")
        return task.confirm_submission(job, choice, refresh)

    trace = ReviewTrace(report=report, confirm=confirm, verify_retry=task.retry_id == key,
                        persist_resume=True)

    def audit(spec: FieldSpec, outcome: str) -> None:
        # 表单结构与技术答题轮次分别记录，个人资料、模型上下文均不写入答题日志。
        if task.audit_path:
            record = dict(job_id=key, outcome=outcome, **spec.payload())
            try:
                with task.audit_path.with_suffix(".questions.jsonl").open("a", encoding="utf8") as file:
                    file.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError:
                task.note(f"{key} · 未能写入题目记录", "warn")

    def make_letter() -> str:
        from src.harness.candidate import load_profile
        from src.harness.router import Router
        guard()
        ensure_materials(job, load_profile(), None, Router(), choice)
        source, text = job_documents(job, choice)
        if source != resume or digest(source) != package.checksum:
            raise DocumentCheck("求职信生成期间简历已变化")
        guard()
        task.attachment(job, choice, "已按该岗位定制并核验求职信")
        return text

    def make_pdf(path: Path) -> None:
        from src.panel.documents import letter_pdf
        text = make_letter()
        letter_pdf(job, text, path)
        task.attachment(job, choice, "已逐字核对求职信 PDF · SHA256=" + digest(path))

    trace.cover_pdf = make_pdf
    resolver = LinkedInAnswers(job.title, task.plan.model, lambda msg: task.note(f"{key} · {msg}"), audit=audit,
                               letter=make_letter, location=job.location or "", description=job.description,
                               trace=answer_logger(task, "linkedin", key))
    trace.check_profile = lambda section, text: check_cards(section, text, resolver.profile)
    # 找不到上传入口时还未占用上传记录，重试可以完成首次保存。已尝试过则只读缓存。
    record = UploadRecord("linkedin", resume, db.path.parent / "resume_versions")
    result = review(driver, db, package, True, DAILY_LIMIT, cache_only=record.path.exists(), answers=answers,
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
            if getattr(task.plan, "auto_confirm", False) is True:
                task.preview.archive(driver, task.id, job.get_platform_data("job_id"), "receipt")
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
