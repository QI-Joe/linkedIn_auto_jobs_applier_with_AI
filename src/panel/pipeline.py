"""一轮按关键词顺序检索，达标即停。分页和关键词之间共享职位去重。"""
from datetime import datetime, timezone

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.remote.webdriver import WebDriver

from src.panel import browser
from src.panel.config import DAILY_LIMIT
from src.panel.models import Screen
from src.panel.runner import Pause, Task
from src.panel.search import expiry
from src.preparation.history import DEFAULT_HISTORY, JobHistory, onsite_eligible
from src.utils.job import Job


def check_budget(task: Task, db: JobHistory) -> None:
    task.check()
    if task.plan.submit and not db.remaining(task.plan.platform, DAILY_LIMIT):
        raise Pause("今天的共享额度已用完，请次日检查任务后再恢复")


def process(task: Task, driver: WebDriver, db: JobHistory, screen: Screen,
            page: int, card: Job, observed: datetime) -> None:
    key = card.get_platform_data("job_id")
    plan = task.plan
    if not key.isascii() or not key.isdecimal() or key in task.seen:
        return
    stored = db.get(plan.platform, key)
    if stored and stored.apply_method in ("Applied", "UnknownSubmission"):
        return
    task.count("scanned")
    label = card.date_posted or card.get_platform_data("card_text", "")
    deadline = expiry(label, plan.hours, observed)
    # LinkedIn 可以忽略自定义秒数，不能仅凭 URL 判断时效。
    if plan.platform == "jobsdb" and "applied" in label.casefold():
        task.seen.add(key)
        return
    if not deadline:
        task.note(f"{key} 发布时间不明确，已跳过")
        return
    if deadline and deadline <= datetime.now(timezone.utc):
        return
    if plan.platform == "linkedin" and card.apply_method != "Easy Apply":
        return
    check_budget(task, db)
    job = browser.detail(driver, task, page, card)
    if not job:
        task.note(f"{key} 详情未核实")
        return
    db.save([job], "browser-detail")
    if not onsite_eligible(job):
        task.seen.add(key)
        return
    task.check()
    task.note(f"筛选 · {job.title} / {job.company}")
    try:
        matched = screen.accepts(job)
    except Exception as exc:
        raise Pause(f"模型评分失败（{type(exc).__name__}），请检查密钥、余额和网络") from None
    task.check()
    if not matched:
        task.seen.add(key)
        return
    task.count("matched")
    if not plan.submit:
        task.seen.add(key)
        task.note(f"匹配 · {key} {job.title} / {job.company}", "ok")
        return

    def guard() -> None:
        task.check()
        if deadline and deadline <= datetime.now(timezone.utc):
            raise ValueError("已超出发布时间范围")

    from src.panel.apply import send
    try:
        result = send(driver, db, job, guard)
    except (TimeoutException, ValueError) as exc:
        browser.inspect_page(driver, plan.platform)
        if "站内未找到唯一可核验的简历" in str(exc):
            raise Pause("未找到可核验的站内缓存简历，未上传新简历") from None
        result = "NEEDS_REVIEW"
    task.seen.add(key)
    if result == "SUCCESS":
        task.count("sent")
        task.note(f"已提交 · {key} {job.title} / {job.company}", "ok")
    else:
        browser.inspect_page(driver, plan.platform)
        task.count("review")
        reason = "雇主问题缺少确认答案" if result == "QUESTIONS" else "附件、问题或页面未核实"
        task.note(f"待核对 · {key} {job.title} · {reason}", "warn")


def cycle(task: Task) -> None:
    db = JobHistory(DEFAULT_HISTORY)
    check_budget(task, db)
    try:
        screen = Screen(task.plan.model)
    except Exception as exc:
        raise Pause(f"模型初始化失败（{type(exc).__name__}），请检查所选模型的 API Key") from None
    with browser.open_browser(headless=task.plan.headless) as driver:
        driver.set_page_load_timeout(35)
        for word in task.plan.keywords:
            with task.lock:
                task.keyword = word
            # 每词最多 5 页，避免首词结果过多使后续关键词一直排不到。
            listed = set()
            for page in range(1, 6):
                check_budget(task, db)
                task.note(f"正在检索 · {word} · 第 {page} 页")
                observed = datetime.now(timezone.utc)
                cards = browser.listing(driver, task, page)
                ids = {card.get_platform_data("job_id") for card in cards}
                if not ids - listed:
                    break
                listed.update(ids)
                db.save(cards, "browser-list")
                for card in cards:
                    task.check()
                    process(task, driver, db, screen, page, card, observed)
                    if task.complete():
                        return
