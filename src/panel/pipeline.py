"""一轮按关键词顺序检索，达标即停。分页和关键词之间共享职位去重。"""
from dataclasses import replace
from datetime import datetime, timezone
from itertools import count
from subprocess import TimeoutExpired

from requests import RequestException
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.remote.webdriver import WebDriver

from src.harness.router import ServiceFailure, TemporaryFailure
from src.panel import browser
from src.panel.config import DAILY_LIMIT
from src.panel.models import Screen
from src.panel.resumes import select_resume
from src.panel.runner import Pause, QuotaReached, Task
from src.panel.retries import RetryQueue
from src.utils.interaction import pacing
from src.panel.screening import Decision
from src.panel.search import expiry
from src.preparation.attachments import CacheConflict
from src.preparation.history import DEFAULT_HISTORY, JobHistory, onsite_eligible
from src.utils.job import Job


def check_budget(task: Task, db: JobHistory) -> None:
    task.check()
    if task.plan.submit and not db.remaining(task.plan.platform, DAILY_LIMIT):
        raise QuotaReached()


def prepare_materials(task: Task, screen: Screen, job: Job, decision: Decision) -> None:
    """两种材料模式共用本轮复核结果，只有返回成功后才能进入申请表。"""
    from src.harness.application import ensure_materials
    from src.harness.workflow import destination
    from src.jobsdb.text_application import DocumentCheck

    key = job.get_platform_data("job_id")
    if task.plan.model != "harness" or not decision.verdict:
        raise Pause(f"{key} 缺少本轮双轮复核记录，未准备材料")
    folder = destination(job) / "supplied"
    task.note(f"{key} · 校验原版 PDF，准备岗位求职信")
    try:
        outcome = ensure_materials(job, screen.profile, decision.verdict, screen.router, decision.resume)
        if outcome not in ("created", "reused"):
            raise Pause(f"{key} 未确认岗位材料，停止进入申请表")
        action = "已生成" if outcome == "created" else "已核验并复用"
        task.attachment(job, decision.resume, f"原版简历 {decision.resume} · {action}求职信 · {folder}")
    except TemporaryFailure as exc:
        raise DocumentCheck(f"求职信生成请求失败 · {exc}") from None
    except ServiceFailure as exc:
        raise Pause(f"{key} · {exc}") from None
    except DocumentCheck:
        # 当前职位的材料冲突交给上层记录，其他职位可以继续。
        raise
    except (OSError, RuntimeError, ValueError, RequestException, TimeoutExpired) as exc:
        # 服务调用可能带有个人信息。仅展示阶段及异常类型，不转发原始响应。
        raise Pause(f"{key} 材料生成停止（{type(exc).__name__}），请核对主 YAML、"
                    f"OpenRouter 预算及 {folder} 中的生成状态。未进入申请表") from None


def choose_version(job: Job, decision: Decision) -> Decision:
    # 模型仍保留初始建议。只有本机实际存在的版本才能作为最终附件。
    try:
        choice, why = select_resume(job, decision.resume)
    except (FileNotFoundError, ValueError) as exc:
        return replace(decision, action="review", reason=f"选版失败 · {exc}")
    return replace(decision, resume=choice, reason=f"{decision.reason} · {choice} · {why}")


def process(task: Task, driver: WebDriver, db: JobHistory, screen: Screen,
            page: int, card: Job, observed: datetime) -> None:
    key = card.get_platform_data("job_id")
    plan = task.plan
    task.check()
    if key in task.seen:
        return

    def defer(reason: str) -> None:
        task.unverified[key] = (card, task.keyword, reason)
        task.explain(card, Decision(None, reason + "，后续关键词可复核", "前置检查"))

    def skip(reason: str, source: Job = card) -> None:
        task.explain(source, Decision(None, reason, "前置检查"))
        if source.apply_method == "External":
            task.follow_up(source, reason)
        task.record(key, "skipped")

    if not key.isascii() or not key.isdecimal():
        return skip("职位 ID 无效")
    stored = db.get(plan.platform, key)
    if stored and stored.apply_method in ("Applied", "UnknownSubmission"):
        return skip("历史已投递" if stored.apply_method == "Applied" else "上次提交结果待核实，避免重复投递")
    label = card.date_posted or card.get_platform_data("card_text", "")
    deadline = expiry(label, plan.hours, observed)
    # LinkedIn 可以忽略自定义秒数，不能仅凭 URL 判断时效。
    if plan.platform == "jobsdb" and "applied" in label.casefold():
        return skip("列表标记已投递")
    if not deadline and plan.platform == "jobsdb":
        return skip("发布时间不明确")
    if deadline and deadline <= datetime.now(timezone.utc):
        return skip("超出发布时间范围")
    methods = {"Applied": "页面标记已投递", "External": "需要站外申请"}
    if card.apply_method in methods:
        return skip(methods[card.apply_method])
    if plan.platform == "linkedin" and card.apply_method != "Easy Apply":
        return defer("列表未确认 Easy Apply")
    previous = task.unverified.get(key)
    if previous and previous[1] == task.keyword and not deadline and previous[0].apply_method == card.apply_method:
        return
    check_budget(task, db)
    with task.lock:
        task.preview.bind(key)
    job = browser.detail(driver, task, page, card)
    if not job:
        if plan.platform == "linkedin":
            if getattr(plan, "auto_confirm", False) is True:
                if task.preview.archive(driver, task.id, key, "detail"):
                    task.note(f"{key} · 详情核实失败，已保存截图至 log/receipts/{task.id}")
            return defer("未能核实职位详情")
        return skip("未能核实职位详情")
    task.preview.capture(driver, f"{key} · 职位详情")
    db.save([job], "browser-detail")
    if not onsite_eligible(job):
        expected = "Quick Apply" if plan.platform == "jobsdb" else "Easy Apply"
        reason = "站内申请链接未通过校验" if job.apply_method == expected else f"详情未确认 {expected}"
        return skip(methods.get(job.apply_method, reason), job)
    if plan.platform == "linkedin":
        details = expiry(job.get_platform_data("detail_time") or "", plan.hours, observed)
        refreshed = expiry(job.date_posted or job.get_platform_data("card_text", ""), plan.hours, observed)
        known = [stamp for stamp in (deadline, details, refreshed) if stamp]
        if not known:
            return defer("列表和详情均未确认发布时间")
        deadline = min(known)
        if deadline <= datetime.now(timezone.utc):
            return skip("详情已超出发布时间范围", job)
        if details:
            task.note(f"{key} · 已复核详情发布时间")
    task.check()
    try:
        decision = screen.evaluate(job)
    except TemporaryFailure as exc:
        reason = f"模型筛选重试后仍失败 · {exc}"
        task.explain(job, Decision(None, reason, "待核对", action="review"))
        task.follow_up(job, reason)
        task.record(key, "screen_review")
        return
    except (ValueError, RuntimeError) as exc:
        if plan.model == "harness":
            raise Pause(f"{key} 双轮复核已暂停 · {exc}") from None
        raise Pause(f"{key} 评分结果无效，需要岗位分类、1–10 分的整数和理由，已暂停") from None
    except Exception as exc:
        raise Pause(f"{key} 模型评分失败（{type(exc).__name__}），请检查密钥、余额和网络") from None
    if decision.passed and (plan.submit or plan.draft):
        decision = choose_version(job, decision)
    task.explain(job, decision)
    task.check()
    if not decision.passed:
        if decision.category == "blocked" or decision.action == "review":
            task.follow_up(job, decision.reason)
        task.record(key, "screen_review" if decision.action == "review" else "skipped")
        return
    from src.jobsdb.text_application import DocumentCheck
    if plan.platform == "jobsdb" and plan.submit and not plan.draft:
        raise Pause("JobsDB 完整申请必须启用自动生成材料")
    if plan.draft:
        try:
            prepare_materials(task, screen, job, decision)
        except DocumentCheck as exc:
            task.follow_up(job, str(exc))
            # 草稿目标只计算实际可用的材料。首个冲突不能让目标 1 提前结束。
            task.record(key, "screen_review" if plan.platform == "jobsdb" else "review")
            task.note(f"材料待核对 · {key} {job.title} · {exc}", "warn")
            return
        # 模型、排版可能耗时。停止指令和配额变化必须在打开申请表前生效。
        check_budget(task, db)
    if not plan.submit:
        task.record(key, "matched")
        return

    deliver(task, driver, db, job, decision, deadline)


def deliver(task: Task, driver: WebDriver, db: JobHistory, job: Job,
            decision: Decision, deadline: datetime | None) -> None:
    plan = task.plan
    key = job.get_platform_data("job_id")

    def guard() -> None:
        task.check()
        if deadline and deadline <= datetime.now(timezone.utc):
            raise ValueError("已超出发布时间范围")

    from src.jobsdb.text_application import DocumentCheck
    from src.panel.apply import Review, send
    from src.panel.documents import LetterCheckError
    try:
        try:
            result = send(driver, db, job, guard, task, decision.resume)
        except Exception:
            if getattr(plan, "auto_confirm", False) is True:
                task.preview.archive(driver, task.id, key, "unknown")
            raise
    except TemporaryFailure as exc:
        result = Review(f"模型答题或写信重试后仍失败 · {exc}")
    except ServiceFailure as exc:
        raise Pause(f"{key} · {exc}") from None
    except CacheConflict as exc:
        raise Pause(f"{key} · {decision.resume} · {exc}") from None
    except (LetterCheckError, DocumentCheck) as exc:
        result = Review(str(exc))
    except FileNotFoundError:
        if plan.platform != "jobsdb":
            raise
        result = Review("申请依赖的本机文件缺失，请核对职位材料及问答配置")
    except (TimeoutException, ValueError) as exc:
        browser.inspect_page(driver, plan.platform)
        if isinstance(exc, TimeoutException):
            result = Review("页面等待超时", True)
        else:
            # 只记录失败的位置，不输出原始表单值或包含个人资料的异常。
            import traceback
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            result = Review(f"申请核验失败 · {frame.name} 第 {frame.lineno} 行")
    if getattr(plan, "auto_confirm", False) is True and result != "SUCCESS":
        if task.preview.archive(driver, task.id, key, "failure"):
            task.note(f"{key} · 已保存异常页截图至 log/receipts/{task.id}")
    if task.retries:
        if isinstance(result, Review) and result.retryable:
            if task.retries.schedule(key, decision, datetime.now(timezone.utc)):
                task.note(f"{key} · 提交前技术故障，下轮优先复核（最多 3 次）", "warn")
            else:
                task.note(f"{key} · 未继续排队，需手动核对", "warn")
        else:
            task.retries.close(key)
    if result == "SUCCESS":
        task.record(key, "sent")
        task.note(f"已提交 · {key} {job.title} / {job.company}", "ok")
    elif result == "SKIPPED":
        task.note(f"申请阶段跳过 · {key} {job.title} · 未获得成功回执", "warn")
        task.record(key, "skipped")
        check_budget(task, db)
    else:
        browser.inspect_page(driver, plan.platform)
        task.record(key, "review")
        reason = "雇主问题缺少确认答案" if result == "QUESTIONS" else "附件、问题或页面未核实"
        if isinstance(result, Review):
            reason = result.reason
        task.follow_up(job, reason)
        task.note(f"待核对 · {key} {job.title} · {reason}", "warn")


def retry_first(task: Task, driver: WebDriver, db: JobHistory) -> None:
    queue = task.retries = RetryQueue(db)
    now = datetime.now(timezone.utc)
    queue.import_previous(now)
    pending = queue.pending(now)
    task.note(f"近七天有 {len(pending)} 个技术故障岗位，按原评分从高到低复核")
    for item in pending:
        if task.complete():
            break
        check_budget(task, db)
        if item.key in task.seen:
            continue
        job = db.get("linkedin", item.key)
        if not job or not onsite_eligible(job):
            queue.close(item.key)
            continue
        deadline = queue.publication_deadline(item.key, task.plan.hours)
        if not deadline or deadline <= now:
            task.note(f"{item.key} · 旧记录无法证明在本轮发布时间内，等待列表重新核实")
            continue
        decision = choose_version(job, item.decision)
        if not decision.passed or not queue.claim(item.key, task.id):
            continue
        with task.lock:
            task.preview.bind(item.key)
        task.retry_id = item.key
        task.keyword = "优先重试"
        task.observe({item.key})
        task.explain(job, decision)
        try:
            deliver(task, driver, db, job, decision, min(deadline, item.expires))
        finally:
            task.retry_id = ""


def cycle(task: Task) -> None:
    db = JobHistory(DEFAULT_HISTORY)
    check_budget(task, db)
    try:
        screen = Screen(task.plan.model)
    except Exception as exc:
        if task.plan.model == "harness":
            raise Pause("请核对 env/plain_text_resume.yaml 和 OpenRouter 密钥配置") from None
        raise Pause(f"模型初始化失败（{type(exc).__name__}），请检查所选模型的 API Key") from None
    with browser.open_browser(headless=task.plan.headless) as driver, pacing(task.cancel, task.check):
        driver.set_page_load_timeout(35)
        if task.plan.platform == "linkedin" and task.plan.submit:
            retry_first(task, driver, db)
            if task.complete():
                return
        for word in task.plan.keywords:
            with task.lock:
                task.keyword = word
            # 同一关键词的重复页才表示翻页无进展。新词首页可能与旧词重合。
            listed: set[str] = set()
            for page in count(1):
                check_budget(task, db)
                task.note(f"正在检索 · {word} · 第 {page} 页")
                observed = datetime.now(timezone.utc)
                with task.lock:
                    task.preview.bind()
                result = browser.listing(driver, task, page)
                task.preview.capture(driver, f"搜索结果 · 第 {page} 页")
                ids = {card.get_platform_data("job_id") for card in result.cards}
                repeated = ids.issubset(listed)
                if not ids:
                    task.note(f"{word} · 无结果，结束此关键词")
                    break
                listed.update(ids)
                task.observe(ids)
                db.save(result.cards, "browser-list")
                for card in result.cards:
                    task.check()
                    process(task, driver, db, screen, page, card, observed)
                    if task.complete():
                        return
                if repeated:
                    task.note(f"{word} · 翻页未发现新职位，结束此关键词")
                    break
                if result.last:
                    task.note(f"{word} · 已到最后一页")
                    break
