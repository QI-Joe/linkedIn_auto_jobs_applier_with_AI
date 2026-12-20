"""单个专用 Chrome 配置按任务串行使用。停止、恢复和状态查询均不依赖打开的网页。"""
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from threading import Event, RLock, Thread
from uuid import uuid4

from src.panel.config import Plan


class Pause(Exception):
    """仅包含可显示的诊断，不转发第三方异常正文。"""


class Stopped(Exception):
    pass


class Task:
    def __init__(self, plan: Plan, cycle: Callable[["Task"], None], interval: int) -> None:
        self.plan = plan
        self.id = uuid4().hex
        self.cycle = cycle
        self.interval = interval
        self.lock = RLock()
        self.cancel = Event()
        self.state = "running"
        self.keyword = ""
        self.events = deque(maxlen=80)
        self.counts = dict(scanned=0, matched=0, sent=0, review=0)
        self.seen: set[str] = set()
        self.thread = Thread(target=self.run, name="panel-runner")

    def snapshot(self) -> dict:
        with self.lock:
            return dict(id=self.id, plan=asdict(self.plan), state=self.state, keyword=self.keyword,
                        events=list(self.events), **self.counts)

    def note(self, message: str, kind: str = "info") -> None:
        with self.lock:
            self.events.appendleft(dict(time=datetime.now().strftime("%H:%M:%S"), text=message, kind=kind))

    def count(self, name: str) -> None:
        with self.lock:
            self.counts[name] += 1

    def complete(self) -> bool:
        return self.counts["sent" if self.plan.submit else "matched"] >= self.plan.target

    def check(self) -> None:
        if self.cancel.is_set():
            raise Stopped()

    def stop(self) -> None:
        with self.lock:
            self.cancel.set()
            if self.state == "paused":
                self.state = "stopped"
                self.note("任务已停止")
            elif self.state in ("running", "waiting"):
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
            while not self.complete():
                self.check()
                mode = "无头" if self.plan.headless else "有头"
                self.note(f"正在启动专用 Chrome（{mode}模式）")
                self.cycle(self)
                if self.complete():
                    break
                with self.lock:
                    self.check()
                    self.state = "waiting"
                    self.note(f"本轮检索结束，{self.interval // 60} 分钟后查找新职位")
                if self.cancel.wait(self.interval):
                    raise Stopped()
                with self.lock:
                    self.check()
                    self.state = "running"
            end, message = "done", "目标已达成，已停止检索和提交"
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
                self.state = end
                self.note(message, {"paused": "warn", "done": "ok"}.get(end, "info"))


class Engine:
    def __init__(self, cycle: Callable[[Task], None], interval: int = 1800) -> None:
        self.lock = RLock()
        self.cycle = cycle
        self.interval = interval
        self.task: Task | None = None
        self.closing = False

    def status(self) -> dict:
        with self.lock:
            return self.task.snapshot() if self.task else {"state": "idle"}

    def command(self, action: str, data: dict) -> None:
        with self.lock:
            if self.closing:
                raise ValueError("服务正在关闭")
            if action == "start":
                if self.status()["state"] not in {"idle", "stopped", "done"}:
                    raise ValueError("已有任务，请先停止再切换")
                self.task = Task(Plan.parse(data), self.cycle, self.interval)
                self.task.thread.start()
                return
            if data.get("id") != (self.task.id if self.task else None):
                raise ValueError("任务已更新，请刷新页面")
            if action == "shutdown":
                self.closing = True
                if self.task:
                    self.task.stop()
            elif action == "stop" and self.task:
                self.task.stop()
            elif action == "resume" and self.task:
                self.task.resume()
            else:
                raise ValueError("无效操作")
