"""单个专用 Chrome 配置按任务串行使用。停止、恢复和状态查询均不依赖打开的网页。"""
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
from threading import Event, RLock, Thread
from time import monotonic
from uuid import uuid4

from src.panel.screening import Decision
from src.panel.preview import Preview
from src.panel.retries import RetryQueue
from src.panel.config import MODELS, Plan
from src.utils.job import Job


class Pause(Exception):
    """仅包含可显示的诊断，不转发第三方异常正文。"""


class QuotaReached(Exception):
    """共用额度已用尽，本次任务正常结束。"""


class Stopped(Exception):
    pass


class Task:
    def __init__(self, plan: Plan, cycle: Callable[["Task"], None]) -> None:
        self.plan = plan
        self.id = uuid4().hex
        self.cycle = cycle
        self.lock = RLock()
        self.cancel = Event()
        self.preview = Preview(plan.platform)
        self.state = "running"
        self.keyword = ""
        self.approval: dict | None = None
        self.decided = Event()
        self.approved = False
        self.retries: RetryQueue | None = None
        self.retry_id = ""
        self.events = deque(maxlen=80)
        self.finish_reason = ""
        self.audit_path: Path | None = None
        self.scores: dict[str, Decision] = {}
        self.followups: dict[str, dict] = {}
        self.counts = dict(scanned=0, matched=0, sent=0, skipped=0, review=0)
        # 整页发现的岗位可能多于实际处理的岗位，提前达标时不能把剩余项算作跳过。
        self.found: set[str] = set()
        self.seen: set[str] = set()
        self.unverified: dict[str, tuple[Job, str, str]] = {}
        self.thread = Thread(target=self.run, name="panel-runner")

    def snapshot(self) -> dict:
        with self.lock:
            scores = [value for value in self.scores.values() if value.scored]
            return dict(id=self.id, plan=asdict(self.plan), state=self.state, keyword=self.keyword,
                        events=list(self.events), found=len(self.found), finish_reason=self.finish_reason,
                        approval=None if self.decided.is_set() else self.approval,
                        preview_job_id=self.preview.job_id,
                        scored=len(scores), passed=sum(item.passed for item in scores),
                        unscored=len(self.scores) - len(scores),
                        followups=list(self.followups.values()),
                        audit_file=str(self.audit_path) if self.audit_path else "",
                        **self.counts)

    def confirm_submission(self, job: Job, resume: str, refresh: Callable[[], None]) -> bool:
        """只对本次审阅有效，等待期间可停止，超时未确认则留给人工。"""
        with self.lock:
            self.check()
            self.decided.clear()
            self.approved = False
            self.approval = dict(token=uuid4().hex, job_id=job.get_platform_data("job_id"),
                                 company=job.company, title=job.title, resume=resume)
            self.preview.bind(self.approval["job_id"], self.approval["token"])
            self.note("审阅完成，等待确认这份 LinkedIn 申请，5 分钟未确认将跳过")
        try:
            deadline = monotonic() + 300
            while monotonic() < deadline:
                self.check()
                refresh()
                if self.decided.wait(min(1, max(0, deadline - monotonic()))):
                    self.check()
                    return self.approved and monotonic() < deadline
            return False
        finally:
            with self.lock:
                self.approval = None
                self.preview.bind(job.get_platform_data("job_id"))

    def decide(self, data: dict) -> None:
        with self.lock:
            if (not self.approval or self.state != "running" or self.decided.is_set()
                    or data.get("token") != self.approval["token"] or type(data.get("approve")) is not bool):
                raise ValueError("申请已变化，请刷新并重新核对")
            self.approved = data["approve"]
            self.decided.set()

    def note(self, message: str, kind: str = "info") -> None:
        with self.lock:
            self.events.appendleft(dict(time=datetime.now().strftime("%H:%M:%S"), text=message, kind=kind))

    def explain(self, job: Job, decision: Decision) -> None:
        """日志保留每次筛选，工作台按岗位去重，恢复任务不会重复计数。"""
        key = job.get_platform_data("job_id")
        if self.audit_path:
            entry = dict(time=datetime.now().astimezone().isoformat(), task_id=self.id,
                         platform=self.plan.platform, keyword=self.keyword, job_id=key,
                         title=job.title, company=job.company, category=decision.category, reason=decision.reason,
                         model=MODELS[self.plan.model][1] if decision.scored and not self.retry_id else None,
                         reused_score=bool(self.retry_id),
                         action=decision.action, evidence=decision.evidence,
                         assessment=decision.verdict.report() if decision.verdict else None,
                         resume=decision.resume if decision.passed else None,
                         score=decision.score, threshold=decision.threshold, passed=decision.passed)
            try:
                self.audit_path.parent.mkdir(parents=True, exist_ok=True)
                with self.audit_path.open("a", encoding="utf-8") as log:
                    log.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError:
                raise Pause("无法写入筛选记录，请检查 data_folder/screening 的权限和磁盘空间") from None
        with self.lock:
            self.scores[key] = decision
            self.note(f"{decision.label} · {key} {job.title} / {job.company} · {decision.reason}",
                      "ok" if decision.passed else "info")

    def attachment(self, job: Job, choice: str, message: str) -> None:
        """保留附件阶段的回读证据，不保存简历内容或雇主答案。"""
        key = job.get_platform_data("job_id")
        self.note(f"{key} · {choice} · {message}")
        if self.audit_path:
            row = dict(time=datetime.now().astimezone().isoformat(), platform=job.platform,
                       job_id=key, title=job.title, company=job.company, resume=choice, message=message)
            try:
                with self.audit_path.with_suffix(".attachments.jsonl").open("a", encoding="utf-8") as log:
                    log.write(json.dumps(row, ensure_ascii=False) + "\n")
            except OSError:
                self.note("附件记录未能保存，请核对本轮工作台", "warn")

    def follow_up(self, job: Job, reason: str) -> None:
        """只生成核实过的平台详情链接，页面里的外部 URL 不能直接进入工作台。"""
        key = job.get_platform_data("job_id")
        if not key.isascii() or not key.isdecimal():
            return
        base = "https://hk.jobsdb.com/job/" if self.plan.platform == "jobsdb" else "https://www.linkedin.com/jobs/view/"
        item = dict(job_id=key, title=job.title, company=job.company, reason=reason, url=base + key)
        with self.lock:
            self.followups[key] = item
        if self.audit_path:
            try:
                with self.audit_path.with_suffix(".followup.jsonl").open("a", encoding="utf-8") as log:
                    log.write(json.dumps(item, ensure_ascii=False) + "\n")
            except OSError:
                self.note("需跟进列表未写入磁盘，请在本轮工作台查看", "warn")

    def observe(self, ids: set[str]) -> None:
        with self.lock:
            self.found.update(ids)

    def finish_unverified(self) -> None:
        # 延迟计数，后续关键词或详情补齐信息后同一岗位只入账一次。
        for key, (job, _, reason) in self.unverified.items():
            if key not in self.seen:
                self.follow_up(job, reason)
                self.record(key, "skipped")
        self.unverified.clear()

    def record(self, key: str, result: str) -> None:
        """只有岗位得到明确处理结果才入账。暂停后可重新处理未完成的岗位。"""
        with self.lock:
            if key in self.seen:
                return
            self.found.add(key)
            self.seen.add(key)
            self.counts["scanned"] += 1
            if result in {"sent", "matched", "review"}:
                self.counts["matched"] += 1
            if result in {"skipped", "review", "screen_review"}:
                self.counts["skipped"] += 1
            if result == "screen_review":
                self.counts["review"] += 1
            if result in {"sent", "review"}:
                self.counts[result] += 1

    def summary(self, reason: str) -> str:
        title = {"target": "已达目标", "exhausted": "已遍历全部可用职位", "quota": "今日提交额度已用完"}[reason]
        counts = self.counts
        outcome = f"成功投递 {counts['sent']} 份" if self.plan.submit else f"匹配 {counts['matched']} 个"
        return (f"{title}。去重后找到 {len(self.found)} 个，已检查 {counts['scanned']} 个，"
                f"{outcome}，跳过 {counts['skipped']} 个（含待核对 {counts['review']} 个）。")

    def complete(self) -> bool:
        return self.counts["sent" if self.plan.submit else "matched"] >= self.plan.target

    def check(self) -> None:
        if self.cancel.is_set():
            raise Stopped()

    def stop(self) -> None:
        with self.lock:
            self.cancel.set()
            self.preview.clear()
            if self.state == "paused":
                self.state = "stopped"
                self.note("任务已停止")
            elif self.state == "running":
                self.state = "stopping"
                self.note("停止接收新岗位，等待当前操作返回")

    def resume(self) -> None:
        with self.lock:
            if self.state != "paused":
                raise ValueError("只能恢复暂停的任务")
            self.state = "running"
            self.thread = Thread(target=self.run, name="panel-runner")
            self.thread.start()

    def run(self) -> None:
        end, message = "stopped", "任务已停止"
        try:
            self.check()
            mode = "无头" if self.plan.headless else "有头"
            self.note(f"正在启动专用 Chrome（{mode}模式）")
            # 一个启动指令只运行一轮。正常返回表示达标或所有关键词已处理完毕。
            self.cycle(self)
            self.finish_unverified()
            self.check()
            end = "done"
            self.finish_reason = "target" if self.complete() else "exhausted"
            message = self.summary(self.finish_reason)
        except QuotaReached:
            end, self.finish_reason = "done", "quota"
            message = self.summary(self.finish_reason)
        except Stopped:
            pass
        except Pause as exc:
            end, message = "paused", str(exc)
        except Exception as exc:
            # 任务线程隔离错误。SDK 异常可能带密钥，不能原样发给浏览器。
            end, message = "paused", f"执行中断（{type(exc).__name__}），请核对配置和页面后再继续"
        finally:
            with self.lock:
                if self.cancel.is_set() and end == "paused":
                    self.note(message, "warn")
                    end, message = "stopped", "任务已停止"
                self.preview.clear()
                self.state = end
                self.note(message, {"paused": "warn", "done": "ok"}.get(end, "info"))


class Engine:
    def __init__(self, cycle: Callable[[Task], None]) -> None:
        self.lock = RLock()
        self.cycle = cycle
        self.task: Task | None = None
        self.closing = False

    def status(self) -> dict:
        with self.lock:
            return self.task.snapshot() if self.task else {"state": "idle"}

    def preview(self, data: dict) -> dict[str, str]:
        with self.lock:
            task = self.task
            if not task or self.closing or data.get("id") != task.id:
                return {}
            with task.lock:
                # 旧页面的迟到请求既不能读新图，也不能收起当前预览。
                if (data.get("job_id", "") != task.preview.job_id
                        or data.get("token", "") != task.preview.token
                        or (task.preview.token and task.decided.is_set())):
                    return {}
                if task.state != "running" or data.get("view") is not True:
                    task.preview.clear()
                    return {}
                return task.preview.poll()

    def command(self, action: str, data: dict) -> None:
        with self.lock:
            if self.closing:
                raise ValueError("服务正在关闭")
            if action == "start":
                if self.status()["state"] not in {"idle", "stopped", "done"}:
                    raise ValueError("已有任务，请先停止再切换")
                self.task = Task(Plan.parse(data), self.cycle)
                self.task.thread.start()
                return
            if data.get("id") != (self.task.id if self.task else None):
                raise ValueError("任务已更新，请刷新页面")
            if action == "shutdown":
                self.closing = True
                if self.task:
                    self.task.stop()
            elif action == "decide" and self.task:
                self.task.decide(data)
            elif action == "stop" and self.task:
                self.task.stop()
            elif action == "resume" and self.task:
                self.task.resume()
            else:
                raise ValueError("无效操作")
