"""CTgoodjobs 单岗筛选。只查历史和选简历，未提交时不写投递记录。"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import re
import sqlite3
from unicodedata import normalize

from src.frontend.catalog import checked_detail
from src.panel.models import Screen
from src.panel.resumes import select_resume
from src.preparation.history import DEFAULT_HISTORY
from src.utils.job import Job


HK = timezone(timedelta(hours=8))
WEEK = timedelta(days=7)


def _recent(label: str, now: datetime) -> bool:
    # 相对时间按已过去的整天/小时显示，7d ago 无法证明在 168 小时内。
    label = label.strip()
    match = re.fullmatch(r"(\d{1,5})\s*([dhms])\s+ago", label.casefold())
    if match:
        seconds = {"d": 86400, "h": 3600, "m": 60, "s": 1}
        return int(match[1]) * seconds[match[2]] < WEEK.total_seconds()
    try:
        posted = datetime.fromisoformat(label.replace("Z", "+00:00"))
    except ValueError:
        return False
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=HK)
    return timedelta() <= now - posted <= WEEK


def _key(value: str, *, company: bool = False) -> str:
    # 保留 C++ 和 C# 的差异，统一两站公司后缀 Limited / Ltd. 和排版。
    text = normalize("NFKC", value).casefold()
    if company:
        text = re.sub(r"\b(?:ltd|limited)\.?\s*$", "", text)
    return re.sub(r"[^\w+#]+", "", text)


def duplicate_reason(detail: dict) -> str:
    """点击前可再次调用。LinkedIn 已占用但回执未定的 UNKNOWN 同样算已尝试。"""
    company = _key(detail["company"], company=True)
    title = _key(detail["title"])
    if not company or not title:
        return "缺少可核对的公司或岗位名称"
    uri = DEFAULT_HISTORY.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for platform, job_id, status, data in db.execute("""
            SELECT a.platform, a.job_id, a.status, j.data
            FROM attempts AS a LEFT JOIN jobs AS j USING (platform, job_id)
            WHERE a.status IN ('SUCCESS', 'UNKNOWN')
        """):
            old = json.loads(data) if data else {}
            if ((platform == "ctgoodjobs" and job_id == detail["id"])
                    or (_key(old.get("company") or "", company=True) == company
                        and _key(old.get("title") or "") == title)):
                return f"{platform}/{job_id} 已有同岗投递记录（{status}）"
    return ""


def select(card: dict, detail: dict, screen: Screen) -> tuple[str, str]:
    """核对列表与详情，再复用工作台的岗位判断和原版 PDF 选版。"""
    if not card.get("id") or card["id"] != detail.get("id"):
        return "", "列表与详情的职位编号不一致"
    try:
        checked_detail("ctgoodjobs", card)
        link = checked_detail("ctgoodjobs", detail)
    except (KeyError, ValueError):
        return "", "职位链接与编号不一致"
    for field in ("title", "company"):
        key = _key(detail.get(field) or "", company=field == "company")
        if not key or key != _key(card.get(field) or "", company=field == "company"):
            return "", "列表与详情的职位名称或公司缺失或不一致"
    if detail.get("apply_method") != "ctgoodjobs" or not (detail.get("description") or "").strip():
        return "", "未核实站内申请入口或职位正文"
    now = datetime.now(HK)
    dates = [row["posted"] for row in (card, detail) if row.get("posted")]
    if not dates or not all(_recent(value, now) for value in dates):
        return "", "无法确认职位在最近 7 天内发布"
    if reason := duplicate_reason(detail):
        return "", reason
    job = Job(detail["title"], detail["company"], detail.get("location") or card.get("location", ""),
              link, detail["apply_method"], platform="ctgoodjobs", description=detail["description"],
              date_posted=dates[-1], platform_specific_data={"job_id": detail["id"]})
    decision = screen.evaluate(job)
    if not decision.passed:
        return "", decision.reason
    version, reason = select_resume(job, decision.resume)
    if version not in {"Agent", "AI", "Software"}:
        return "", f"需要核对简历版本 {version}"
    # 模型调用期间其他平台可能已进入提交阶段，重新读取最新尝试记录。
    if duplicate := duplicate_reason(detail):
        return "", duplicate
    return version, f"{decision.reason} · {reason}"
