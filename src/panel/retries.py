"""LinkedIn 已通过评分的技术故障队列。提交状态始终以历史库为准。"""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re

from src.panel.screening import Decision
from src.preparation.history import JobHistory, onsite_eligible


@dataclass(frozen=True)
class Retry:
    key: str
    decision: Decision
    expires: datetime


def records(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue  # 日志末行可能因中断未写全，不据此恢复申请。
        if isinstance(record, dict):
            rows.append(record)
    return rows


class RetryQueue:
    def __init__(self, db: JobHistory) -> None:
        self.db = db
        with closing(db.connect()) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS linkedin_retries (
                job_id TEXT PRIMARY KEY, score INTEGER NOT NULL, category TEXT NOT NULL,
                resume TEXT NOT NULL, expires REAL NOT NULL, tries INTEGER DEFAULT 0,
                last_task TEXT DEFAULT '', closed INTEGER DEFAULT 0)""")

    def schedule(self, key: str, decision: Decision, when: datetime) -> bool:
        if (not key.isascii() or not key.isdecimal() or not decision.passed
                or not re.fullmatch(r"[\w-]{1,40}", decision.resume)):
            return False
        # 再次失败不刷新七天期限。保留关闭行，旧日志不得重新激活。
        with closing(self.db.connect()) as conn, conn:
            conn.execute("""INSERT OR IGNORE INTO linkedin_retries
                (job_id,score,category,resume,expires) VALUES (?,?,?,?,?)""",
                (key, decision.score, decision.category, decision.resume, (when + timedelta(days=7)).timestamp()))
            return conn.execute("""SELECT 1 FROM linkedin_retries
                WHERE job_id=? AND closed=0 AND tries<3 AND expires>?""", (key, when.timestamp())).fetchone() is not None

    def publication_deadline(self, key: str, hours: int) -> datetime | None:
        """重试期限与发布时间分开计算。相对时间只能以当时的抓取时间为准。"""
        from src.panel.search import expiry
        with closing(self.db.connect()) as conn:
            row = conn.execute("""SELECT data, observed_at FROM observations
                WHERE platform='linkedin' AND job_id=? AND source='browser-detail'
                ORDER BY observed_at DESC, rowid DESC LIMIT 1""", (key,)).fetchone()
        if not row:
            return None
        job = self.db._read_job(row[0], None)
        observed = datetime.fromisoformat(row[1])
        labels = [job.date_posted or job.get_platform_data("card_text", ""), job.get_platform_data("detail_time")]
        times = [expiry(label, hours, observed) for label in labels if label]
        return min((stamp for stamp in times if stamp), default=None)

    def import_previous(self, now: datetime) -> None:
        # 旧版只有审计日志。只恢复明确的提交前技术故障，其他原因不自动推断。
        for log in (self.db.path.parent / "screening").glob("*.followup.jsonl"):
            run = log.name.split(".")[0]
            scores = log.with_name(run + ".jsonl")
            if not re.fullmatch("[0-9a-f]{32}", run) or not scores.is_file():
                continue
            reasons = {row.get("job_id"): row.get("reason") for row in records(log)
                       if isinstance(row.get("job_id"), str)}
            keys = {key for key, reason in reasons.items() if reason in (
                "LinkedIn 上传后核验简历 · 等待超时，未确认页面已就绪",
                "LinkedIn 简历页 · 页面刷新导致原控件失效，未重复点击")}
            if not keys:
                continue
            for row in records(scores):
                key = row.get("job_id")
                if (not isinstance(key, str) or key not in keys or row.get("platform") != "linkedin"
                        or row.get("task_id") != run or row.get("passed") is not True
                        or type(row.get("score")) is not int or not isinstance(row.get("category"), str)
                        or not isinstance(row.get("resume"), str)):
                    continue
                try:
                    when = datetime.fromisoformat(row["time"])
                except (TypeError, ValueError, KeyError):
                    continue
                if when.tzinfo and now - timedelta(days=7) < when <= now:
                    self.schedule(key, Decision(row["score"], "历史技术故障", row["category"], row["resume"]), when)

    def pending(self, now: datetime) -> list[Retry]:
        with closing(self.db.connect()) as conn:
            rows = conn.execute("""SELECT job_id,score,category,resume,expires FROM linkedin_retries
                WHERE closed=0 AND expires>? AND tries<3 ORDER BY score DESC,expires,job_id""",
                (now.timestamp(),)).fetchall()
        items = []
        for key, score, category, resume, expires in rows:
            job = self.db.get("linkedin", key)
            decision = Decision(score, "复用原评分，重新核实站内申请", category, resume)
            if job and onsite_eligible(job) and decision.passed:
                items.append(Retry(key, decision, datetime.fromtimestamp(expires, timezone.utc)))
            else:
                self.close(key)
        return items

    def claim(self, key: str, task_id: str) -> bool:
        with closing(self.db.connect()) as conn, conn:
            return conn.execute("""UPDATE linkedin_retries SET tries=tries+1,last_task=?
                WHERE job_id=? AND closed=0 AND tries<3 AND last_task<>? AND expires>?
                AND NOT EXISTS (SELECT 1 FROM attempts WHERE platform='linkedin' AND job_id=?)""",
                (task_id, key, task_id, datetime.now(timezone.utc).timestamp(), key)).rowcount == 1

    def close(self, key: str) -> None:
        with closing(self.db.connect()) as conn, conn:
            conn.execute("UPDATE linkedin_retries SET closed=1 WHERE job_id=?", (key,))
