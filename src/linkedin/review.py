"""从已核对的材料包进入 LinkedIn 站内申请，遇到未知步骤交给用户。"""
from collections import Counter
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
import json
import shutil
from tempfile import TemporaryDirectory
from pathlib import Path
from urllib.parse import urlsplit
import re

from selenium.common.exceptions import StaleElementReferenceException, TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait

from src.linkedin import scraper
from src.linkedin.upload import resume_picker
from src.linkedin.resume_cache import (FreshUpload, ResumeSaveTimeout, existing_links, remote_digest,
                                       save_for_reuse, select_saved, upload_notice)
from src.linkedin.questions import (Answer, Question, Resolver, complete_step, invalid_titles, question_titles,
                                    repair_rejected, rebind_questions, cover_letter_field)
from src.linkedin.field_spec import FieldSpec
from src.preparation.history import JobHistory, onsite_eligible
from src.preparation.attachments import UploadRecord, resume_name, letter_name
from src.preparation.materials import check_resume, digest
from src.utils.job import Job
from src.utils.ui_ready import action_ready
from src.utils.interaction import before_action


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


def verified_letter_text(expected: list[tuple[Question, Answer]]) -> bool:
    """同页有上传和文本两种方式时，只用本次已回读的唯一求职信文本。"""
    letters = [(q, value) for q, value in expected if cover_letter_field(q.title, q.kind)]
    if len(letters) != 1:
        return False
    question, value = letters[0]
    return isinstance(value, str) and bool(value.strip()) and question.matches(value)


def require_job(url: str, job: Job) -> None:
    current = urlsplit(url)
    expected = urlsplit(job.link).path.rstrip("/")
    paths = {expected}
    if re.fullmatch(r"/jobs/view/[0-9]+", expected) and expected.split("/")[-1] == job.get_platform_data("job_id"):
        paths.add(expected + "/apply")
    if (current.scheme != "https" or current.netloc != "www.linkedin.com"
            or current.path.rstrip("/") not in paths):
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
        WebDriverWait(driver, 15, ignored_exceptions=(StaleElementReferenceException,)).until(scraper.sent_notice)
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
    confirm: Callable[[], bool] | None = None
    cover_pdf: Callable[[Path], None] | None = None
    verify_retry: bool = False
    retryable: bool = False
    persist_resume: bool = False
    check_profile: Callable[[str, str], str] | None = None

    def stop(self, message: str, *, technical: bool = False) -> str:
        self.retryable = technical and self.stage != "审阅页"
        self.reason = f"LinkedIn {self.stage} · {message}"
        self.report(self.reason)
        return "NEEDS_REVIEW"


def review(driver: WebDriver, history: JobHistory, package: Package,
           allow_submit: bool, daily_limit: int, *, cache_only: bool = False,
           answers: dict[str, Answer] | None = None, before_submit: Callable[[], None] | None = None,
           resolver: Resolver | None = None, trace: ReviewTrace | None = None) -> str:
    """只前进已识别的步骤。审阅时必须回显经过验证的附件名。"""
    trace = trace or ReviewTrace()
    with TemporaryDirectory(prefix="resume-") as folder:
        staged = Path(folder) / resume_name(package.resume)
        try:
            result = _advance(driver, history, package, allow_submit, daily_limit, staged,
                              cache_only, answers or {}, before_submit, resolver, trace)
            if result != "RESUME_SAVED":
                return result
            # 只在尚未点击 Review / Submit 的首次保存后回来一次，禁止再次上传。
            trace.verify_retry = True
            trace.stage = "返回原职位"
            return _advance(driver, history, package, allow_submit, daily_limit, staged,
                            True, answers or {}, before_submit, resolver, trace)
        except TimeoutException:
            return trace.stop("等待超时，未确认页面已就绪", technical=True)
        except StaleElementReferenceException:
            return trace.stop("页面刷新导致原控件失效，未重复点击", technical=True)


def _verified_card(driver: WebDriver, package: Package, label: str, upload: FreshUpload) -> tuple | bool:
    """上传后使用新弹窗中的卡片及按钮。不能复用上传前的 DOM。"""
    try:
        require_job(driver.current_url, package.job)
        upload.observe(driver)
        step = scraper.dialog_step(driver)
        if not step:
            return False
        if step[1] != label or not scraper.resume_step(step[0]):
            upload.reason = "页面已变化，无法在原简历页核实附件"
            return False
        if upload.matches(driver, step[0], package.checksum):
            return step
    except StaleElementReferenceException:
        return False
    return False


def _letter_step(driver: WebDriver, package: Package, label: str, filename: str) -> tuple | bool:
    """刚上传的求职信只能在当前岗位、原步骤和所选简历不变时确认。"""
    require_job(driver.current_url, package.job)
    step = scraper.dialog_step(driver)
    if not step or step[1] != label or not scraper.resume_step(step[0]):
        return False
    dialog = step[0]
    if [line.strip() for line in dialog.text.splitlines()].count(filename) != 1:
        return False
    rows = scraper.resume_rows(dialog)
    active = [row for name, radio, row in rows if radio.is_selected() and name != filename]
    letters = [(radio, row) for name, radio, row in rows if name == filename]
    if letters and (len(letters) != 1 or not letters[0][0].is_selected()):
        return False
    if len(active) != 1 or remote_digest(driver, active[0]) != package.checksum:
        return False
    return step


def ready_entry(driver: WebDriver, wait: WebDriverWait) -> WebElement | None:
    # 首屏水合可能替换 Easy Apply。只重新查找，绝不重试点击。
    for _ in range(2):
        start = wait.until(scraper.application_entry)
        if action_ready(driver, start, "Easy Apply"):
            return start
    return None


def ready_forward(driver: WebDriver, dialog: WebElement, label: str, button: WebElement,
                  key: tuple[str, ...], fields: list[WebElement]) -> WebElement | None:
    """前进前允许一次重新定位，只接受同一页上替换的导航按钮。"""
    if label not in {"Next", "Review"}:
        return None
    if action_ready(driver, button, label):
        return button
    # 填写答案可触发框架更新页尾。旧弹窗、题目或答题控件失效时不得沿用已核验的答案。
    current = scraper.dialog_step(driver)
    if not current or current[0] != dialog or current[1] != label or current[2] == button:
        return None
    replacement = current[2]
    if not action_ready(driver, replacement, label):
        return None
    if scraper.step_key(dialog, label) != key:
        return None
    if dialog.find_elements(By.CSS_SELECTOR, "input,select,textarea") != fields:
        return None
    if scraper.needs_input(dialog):
        return None
    return replacement


def _advance(driver: WebDriver, history: JobHistory, package: Package,
             allow_submit: bool, daily_limit: int, staged: Path, cache_only: bool,
             answers: dict[str, Answer], guard: Callable[[], None] | None,
             resolver: Resolver | None, trace: ReviewTrace) -> str:
    job = package.job
    before_action()
    driver.get(job.link)
    wait = WebDriverWait(driver, 15)
    if trace.verify_retry:
        if job.title.casefold() not in driver.title.casefold():
            return trace.stop("重试时职位标题已变化或无法核实")
        if scraper.sent_notice(driver):
            return trace.stop("页面已有成功提示，未重复申请")
    try:
        start = ready_entry(driver, wait)
    except scraper.ApplicationsClosed:
        require_job(driver.current_url, job)
        trace.report("LinkedIn 职位页 · 当前职位已停止接收申请，取消技术重试")
        return "SKIPPED"
    except TimeoutException:
        return trace.stop("等待唯一可用的 Easy Apply 按钮超时", technical=True)
    if start is None:
        return trace.stop("Easy Apply 不可点击")
    before_action()
    require_job(driver.current_url, job)
    if guard:
        guard()
    if not action_ready(driver, start, "Easy Apply"):
        return trace.stop("Easy Apply 状态已变化，未点击", technical=True)
    start.click()
    trace.stage = "打开 Easy Apply"
    verified_name = ""
    cover_name = ""
    fresh: tuple[FreshUpload, WebElement] | None = None

    def finish(dialog: WebElement, button: WebElement, verified_name: str,
               expected: list[tuple[Question, Answer]] | None = None) -> str:
        label = "Submit application"

        def valid_single_page() -> bool:
            if expected is None:
                return True
            # 同名 Resume.pdf 可能有多份，必须复核被选中的那一份。
            rows = scraper.resume_rows(dialog)
            selected = [row for name, radio, row in rows if radio.is_selected() and name == verified_name]
            if len(selected) != 1 or sum(radio.is_selected() for _, radio, _ in rows) != 1:
                return False
            if fresh:
                # 新上传的临时卡片可能没有下载链接。只接受同次上传、同一卡片和完整旧列表。
                upload, card = fresh
                if (selected[0] != card or digest(staged) != package.checksum
                        or not upload.matches(driver, dialog, package.checksum)):
                    return False
            elif remote_digest(driver, selected[0]) != package.checksum:
                return False
            return all(question.matches(value) for question, value in expected)

        trace.stage = "审阅页"
        if not verified_name or verified_name not in [line.strip() for line in dialog.text.splitlines()]:
            return trace.stop("未回显已核实的简历文件名")
        if cover_name and cover_name not in [line.strip() for line in dialog.text.splitlines()]:
            return trace.stop("审阅页没有回显本岗位的求职信文件名")
        trace.report("审阅页已核实简历文件名" + ("和求职信文件名" if cover_name else ""))
        if not allow_submit:
            return trace.stop("仅预览，未提交")
        if not scraper.skip_follow(dialog, job.company):
            return trace.stop("未能核实审阅页的附加勾选项")
        if not action_ready(driver, button, label) or scraper.needs_input(dialog):
            return trace.stop("提交按钮不可用或仍有无效字段")
        # 等待期间页面可能重绘，不能把旧按钮用于变化后的申请。
        if not valid_single_page():
            return trace.stop("单页申请的简历或答案未通过回读")
        original = dialog.text
        if trace.confirm and not trace.confirm():
            return trace.stop("未获得本次提交确认，未发送")
        before_action()
        require_job(driver.current_url, job)
        current = scraper.dialog_step(driver)
        if (not current or current[2] != button or current[1] != label or current[0].text != original or not valid_single_page()
                or scraper.needs_input(current[0]) or not action_ready(driver, button, label)
                or any(c.is_selected() for c in current[0].find_elements(By.CSS_SELECTOR, 'input[type="checkbox"]'))):
            return trace.stop("提交前审阅页有变化，未提交")
        return submit(driver, history, job, button, daily_limit, guard)
    visited = set()
    for _ in range(8):
        dialog, label, button = wait.until(scraper.dialog_step)
        require_job(driver.current_url, job)
        key = scraper.step_key(dialog, label)
        if key in visited:
            return trace.stop("再次遇到同一步骤，未重复点击")
        visited.add(key)
        resume = scraper.resume_step(dialog)
        contact = bool(dialog.find_elements(By.CSS_SELECTOR, 'input[type="tel"]'))
        # 单页申请第一次就显示提交按钮，仍需逐项核对联系方式和简历。
        single = resume and not verified_name and label == "Submit application"
        if label == "Submit application" and not single:
            return finish(dialog, button, verified_name)
        trace.stage = "简历页" if resume else ("联系方式页" if contact else "雇主问题页")
        fields = dialog.find_elements(By.CSS_SELECTOR, "input,select,textarea")
        section = scraper.profile_section(dialog) if not fields and not resume and not contact else ""
        if section:
            trace.stage = "站内工作经历页" if section == "Work experience" else "站内教育经历页"
        trace.report(f"{trace.stage} · 已定位 {label}")
        issues: list[str] = []
        expected: list[tuple[Question, Answer]] = []
        snapshot: list[FieldSpec] = []
        if single and not scraper.skip_follow(dialog, job.company):
            return trace.stop("单页申请存在未核实的勾选项")
        if resume:
            if verified_name or package.checksum != digest(package.resume):
                return trace.stop("重复简历步骤或本地文件已发生变化")
            try:
                verified_name = select_saved(driver, dialog, package.resume, package.checksum)
            except TimeoutException:
                return trace.stop("切换简历后未能核实唯一选中的文件内容，未重复上传", technical=True)
            if verified_name:
                trace.report(f"简历页已复用内容一致的 {verified_name}")
            else:
                if cache_only:
                    return trace.stop("没有可核验的同名简历，当前只允许缓存")
                rows = scraper.resume_rows(dialog)
                if len(rows) >= 3:
                    return trace.stop("已保存三份或更多简历，未找到内容相符的版本，未追加上传")
                before = Counter(name for name, _, _ in rows)
                old_links = existing_links(rows, staged.name)
                if len(old_links) != before[staged.name]:
                    return trace.stop("已有同名简历缺少唯一下载链接，无法核对版本，未重复上传")
                if staged.name in dialog.text and not rows:
                    return trace.stop("同名简历存在但无法区分版本")
                shutil.copyfile(package.resume, staged)
                if package.checksum != digest(staged):
                    return trace.stop("简历在准备上传时发生变化")
                require_job(driver.current_url, job)
                if guard:
                    guard()
                record = UploadRecord("linkedin", staged, history.path.parent / "resume_versions")
                if trace.persist_resume and allow_submit:
                    trace.stage = "求职设置保存简历"
                    trace.report("站内未找到对应版本，正在求职设置中首次保存")
                    try:
                        save_for_reuse(driver, staged, package.checksum, before, record, guard)
                    except ResumeSaveTimeout as exc:
                        return trace.stop(exc.msg or "求职设置加载超时", technical=True)
                    trace.report("已刷新核对站内列表，返回原职位复核简历内容")
                    return "RESUME_SAVED"
                field = scraper.resume_input(dialog)
                dynamic = field is None
                picker = resume_picker(driver, dialog, staged.suffix) if dynamic else nullcontext(field)
                with picker as target:
                    if target is None:
                        return trace.stop("未找到唯一可用的 Upload resume 文件控件")
                    require_job(driver.current_url, job)
                    if guard:
                        guard()
                    before_action()
                    upload = FreshUpload(staged.name, before, upload_notice(driver), old_links)
                    record.reserve()
                    trace.stage = "简历上传"
                    target.send_keys(str(staged.resolve()))
                    trace.stage = "上传后核验简历"
                    if not dynamic and not rows:
                        wait.until(lambda d: staged.name in (target.get_attribute("value") or ""))
                    if dynamic or rows or scraper.resume_rows(dialog):
                        try:
                            dialog, label, button = wait.until(lambda d: _verified_card(d, package, label, upload))
                        except TimeoutException:
                            return trace.stop(upload.reason + "，未重复上传", technical=True)
                trace.stage = "简历页"
                verified_name = staged.name
                if single:
                    chosen = [card for name, radio, card in scraper.resume_rows(dialog)
                              if radio.is_selected() and name == staged.name]
                    if len(chosen) != 1 or not upload.matches(driver, dialog, package.checksum):
                        return trace.stop("无法重新核实本次上传的单页简历")
                    fresh = upload, chosen[0]
                trace.report("已上传并核对 " + verified_name)
            # 切换同名文件会替换单选框。附件核实之后再获取控件，避免重绘丢失同页答案。
            key = scraper.step_key(dialog, label)
            fields = dialog.find_elements(By.CSS_SELECTOR, "input,select,textarea")
        if section:
            if not trace.check_profile:
                return trace.stop("无法核对站内履历")
            original = dialog.text
            problem = trace.check_profile(section, original)
            if problem:
                return trace.stop(problem)
            trace.report(f"{trace.stage} · 已核对站内履历的名称与日期")
        elif not complete_step(dialog, answers, resume, resolver, issues, expected=expected, report=trace.report,
                               company=job.company if single else "", snapshot=snapshot):
            if issues:
                return trace.stop(" / ".join(issues[:8]))
            reason = "存在未识别的简历卡片或附加字段" if resume else (
                "联系方式未完整预填或包含其他字段" if contact else "题目缺少确认答案或控件无法核对")
            if not contact and not resume:
                titles = question_titles(dialog)
                if titles:
                    reason += " · 本页题目 " + " / ".join(titles)
            return trace.stop(reason)
        if resume:
            # 只操作独立的求职信入口。不能复用简历控件或覆盖现有附件。
            cover_buttons = dialog.find_elements(By.XPATH, './/button[normalize-space(.)="Upload cover letter"]')
            if cover_buttons and trace.cover_pdf and verified_letter_text(expected):
                attached = {line.strip() for line in dialog.text.splitlines()
                            if line.strip().lower().endswith((".pdf", ".docx", ".doc"))}
                if attached - {name for name, _, _ in scraper.resume_rows(dialog)}:
                    return trace.stop("已填写求职信但另有未知附件")
                trace.report("已回读本岗求职信文本，不重复上传 PDF")
            elif cover_buttons and trace.cover_pdf:
                if len(cover_buttons) != 1 or single or expected:
                    return trace.stop("求职信上传入口不唯一或同页还含其他问题")
                pdf = staged.parent / letter_name(job.company)
                old_files = {line.strip() for line in dialog.text.splitlines()
                             if line.strip().lower().endswith((".pdf", ".docx", ".doc"))}
                if old_files - {name for name, _, _ in scraper.resume_rows(dialog)}:
                    return trace.stop("页面已有独立附件，未覆盖")
                trace.cover_pdf(pdf)
                require_job(driver.current_url, job)
                if guard:
                    guard()
                checksum = digest(pdf)
                with resume_picker(driver, dialog, ".pdf", cover=True) as target:
                    if target is None or digest(pdf) != checksum:
                        return trace.stop("无法核实求职信上传控件或文件已变化")
                    before_action()
                    require_job(driver.current_url, job)
                    target.send_keys(str(pdf.resolve()))
                    trace.stage = "求职信上传后回读"
                    dialog, label, button = wait.until(lambda d: _letter_step(d, package, label, pdf.name))
                cover_name = pdf.name
                trace.report("已核实上传求职信 " + cover_name + " 并复核原简历")
                trace.stage = "简历页"
                key = scraper.step_key(dialog, label)
                fields = dialog.find_elements(By.CSS_SELECTOR, "input,select,textarea")
        if single:
            if not allow_submit:
                return trace.stop("仅预览，未提交")
            return finish(dialog, button, verified_name, expected)
        if not resume and not contact and expected and scraper.step_key(dialog, label) == key:
            # 只有计划中的目标已重新绑定到当前页，才更新下一步的控件快照。
            current_fields = dialog.find_elements(By.CSS_SELECTOR, "input,select,textarea")
            if current_fields != fields and all(q.field in current_fields and q.matches(v) for q, v in expected):
                fields = current_fields
        # 每次继续都必须有一个新修正且回读通过的字段，不能重复提交同一答案。
        repaired: set[str] = set()
        stage = trace.stage
        while True:
            if not scraper.needs_input(dialog):
                before_action()
                button = ready_forward(driver, dialog, label, button, key, fields)
                if button is None:
                    return trace.stop(f"{label} 按钮被替换或尚不可点击", technical=True)
                require_job(driver.current_url, job)
                if guard:
                    guard()
                previous = scraper.step_key(dialog, label)
                if section and (dialog.text != original or dialog.find_elements(By.CSS_SELECTOR, "input,select,textarea")):
                    return trace.stop("履历核对后页面发生变化，未前进")
                if expected:
                    if previous != key or dialog.find_elements(By.CSS_SELECTOR, "input,select,textarea") != fields:
                        return trace.stop("点击前题目或控件已变化，未前进")
                    if any(not question.matches(value) for question, value in expected):
                        return trace.stop("点击前答案已变化，未前进")
                button.click()
                trace.stage = stage + f"点击 {label} 后"
                try:
                    wait.until(lambda d: scraper.changed_step(d, previous))
                    break
                except TimeoutException:
                    current = scraper.dialog_step(driver)
                    if not current or not scraper.needs_input(current[0]):
                        return trace.stop("未识别到下一页，未重复点击", technical=True)
                except scraper.InvalidAnswer:
                    pass  # 下方统一处理点击后才出现的局部错误。
            current = scraper.dialog_step(driver)
            titles = invalid_titles(current[0]) if current else []
            if (titles and current and not contact and not resume and label in {"Next", "Review"}
                    and current[0] == dialog and current[1] == label and scraper.step_key(dialog, label) == key):
                require_job(driver.current_url, job)
                if guard:
                    guard()
                current_fields = dialog.find_elements(By.CSS_SELECTOR, "input,select,textarea")
                if current_fields != fields:
                    try:
                        rebound = rebind_questions(dialog, snapshot)
                    except ValueError as exc:
                        return trace.stop(str(exc))
                    by_title = {q.title: q for q in rebound}
                    answered = {q.title for q, _ in expected}
                    if (not answered.issubset(by_title)
                            or any(not q.blank() for q in rebound if q.title not in answered)):
                        return trace.stop("页面重绘后题目或选填内容变化")
                    expected = [(by_title[q.title], value) for q, value in expected]
                    fields = current_fields
                if repair_rejected(dialog, expected, resolver, titles, repaired, trace.report):
                    button = current[2]
                    # 受控表单的旧错误可晚于输入值消失。仍报错时不盲点。
                    try:
                        WebDriverWait(driver, 3).until(lambda _: not scraper.needs_input(dialog))
                    except TimeoutException:
                        return trace.stop("修正后平台仍提示字段无效 · " + " / ".join(t[:120] for t in titles))
                    continue
            detail = " / ".join(t[:120] for t in titles) or "无法定位具体字段"
            return trace.stop(f"平台显示 Invalid input · {detail} · 未重复点击")
        trace.report(f"{trace.stage}已进入下一步")
    return trace.stop("已达到单份申请的步骤上限")
