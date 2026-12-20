"""构造香港搜索地址。职位时间只看平台卡片，不从正文猜测。"""
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import quote, urlencode

from src.panel.config import Plan


def address(plan: Plan, keyword: str, page: int, selected: str = "") -> str:
    if plan.platform == "jobsdb":
        slug = quote("-".join(keyword.lower().split()), safe="")
        return f"https://hk.jobsdb.com/{slug}-jobs?daterange={plan.hours // 24}&page={page}"
    query = dict(keywords=keyword, location="Hong Kong", f_AL="true", sortBy="DD",
                 f_TPR=f"r{plan.hours * 3600}", start=str(25 * (page - 1)))
    if selected:
        query["currentJobId"] = selected
    return "https://www.linkedin.com/jobs/search-results/?" + urlencode(query)


def expiry(label: str, hours: int, observed: datetime) -> datetime | None:
    """一小时模式按相对时间区间的最早时刻判断。只有日期的值无法证明一小时内发布。"""
    label = label.strip().lower()
    window = timedelta(hours=hours)
    if re.match(r"^\d{4}-\d\d-\d\dt", label):
        try:
            stamp = datetime.fromisoformat(label.replace("z", "+00:00"))
        except ValueError:
            return None
        if stamp.tzinfo and stamp <= observed:
            return stamp.astimezone(timezone.utc) + window
        return None
    if re.search(r"\bjust now\b|刚刚|剛剛", label):
        return observed + window - timedelta(minutes=1)
    match = re.search(r"(?<![\d.])(\d{1,4})\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|w|秒|分鐘|分钟|小時|小时|天|週|周)\s*(?:ago\b|前)", label)
    if not match:
        return None
    count, unit = match.groups()
    seconds = {"s": 1, "秒": 1, "m": 60, "分": 60, "h": 3600, "小": 3600,
               "d": 86400, "天": 86400, "w": 604800, "週": 604800, "周": 604800}
    # 只精确到天的标签按平台显示的天数处理，避免把第 13 天的职位整批排除。
    elapsed = int(count) * seconds[unit[0]]
    margin = seconds[unit[0]] if hours == 1 else 0
    return observed + window - timedelta(seconds=elapsed + margin)
