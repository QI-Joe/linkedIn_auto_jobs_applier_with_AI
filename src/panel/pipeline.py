"""一轮按关键词顺序检索，达标即停。分页和关键词之间共享职位去重。"""
from datetime import datetime, timezone
from itertools import count

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.remote.webdriver import WebDriver

from src.panel import browser
from src.panel.config import DAILY_LIMIT
from src.panel.models import Screen
from src.panel.runner import Pause, QuotaReached, Task
from src.panel.screening import Decision
from src.panel.search import expiry
from src.preparation.attachments import CacheConflict
from src.preparation.history import DEFAULT_HISTORY, JobHistory, onsite_eligible
from src.utils.job import Job


def check_budget(task: Task, db: JobHistory) -> None:
    task.check()
    if task.plan.submit and not db.remaining(task.plan.platform, DAILY_LIMIT):
        raise QuotaReached()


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
    except (ValueError, RuntimeError) as exc:
        if plan.model == "harness":
            raise Pause(f"{key} 双轮复核已暂停 · {exc}") from None
        raise Pause(f"{key} 评分结果无效，需要岗位分类、1–10 分的整数和理由，已暂停") from None
    except Exception as exc:
        raise Pause(f"{key} 模型评分失败（{type(exc).__name__}），请检查密钥、余额和网络") from None
    task.explain(job, decision)
    task.check()
    if not decision.passed:
        if decision.category == "blocked" or decision.action == "review":
            task.follow_up(job, decision.reason)
        task.record(key, "screen_review" if decision.action == "review" else "skipped")
        return
    if not plan.submit:
        if plan.draft:
            from src.harness.workflow import destination, letter_requirement, prepare_job

            folder = destination(job)
            if not decision.verdict:
                raise Pause("缺少双轮筛选记录，无法生成材料")
            if (folder / "matcher.json").exists():
                task.follow_up(job, "本机已有草稿或写入待核对，请核对职位版本和材料")
                task.record(key, "review")
                return
            letter = "text" if job.platform == "jobsdb" else letter_requirement(job.description)
            task.note(f"{key} · 正在用 Resume Matcher 生成本地草稿")
            try:
                prepare_job(job, screen.profile, decision.verdict, screen.router, letter)
            except (ValueError, RuntimeError, OSError) as exc:
                raise Pause(f"{key} 材料生成停止（{type(exc).__name__}），请核对本机服务和 {folder}") from None
            note = {"text": "含纯文本求职信", "required": "含 PDF 求职信"}.get(letter, "未确认求职信要求，仅 CV")
            task.note(f"{key} · 草稿保存在 {folder}（{note}），未上传", "ok")
        task.record(key, "matched")
        return

    def guard() -> None:
        task.check()
        if deadline and deadline <= datetime.now(timezone.utc):
            raise ValueError("已超出发布时间范围")

    from src.panel.apply import Review, send
    from src.jobsdb.text_application import DocumentCheck
    from src.panel.documents import LetterCheckError
    try:
        result = send(driver, db, job, guard, task, decision.resume)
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
        result = "NEEDS_REVIEW"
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


def cycle(task: Task) -> None:
    db = JobHistory(DEFAULT_HISTORY)
    check_budget(task, db)
    try:
        screen = Screen(task.plan.model)
    except Exception as exc:
        if task.plan.model == "harness":
            raise Pause("请核对 env/harness_profile.json 和 OpenRouter 密钥配置") from None
        raise Pause(f"模型初始化失败（{type(exc).__name__}），请检查所选模型的 API Key") from None
    with browser.open_browser(headless=task.plan.headless) as driver:
        driver.set_page_load_timeout(35)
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
