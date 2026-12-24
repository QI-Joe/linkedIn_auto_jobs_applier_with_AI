"""构造香港搜索地址，只核对卡片和已确认的详情头部时间。"""
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from src.panel.config import Plan


def address(plan: Plan, keyword: str, page: int, selected: str = "") -> str:
    if plan.platform == "jobsdb":
        slug = quote("-".join(keyword.lower().split()), safe="")
        # 站点只有预设范围，17 天在本地按发布时间再次收窄。
        days = 31 if plan.hours == 408 else plan.hours // 24
        return f"https://hk.jobsdb.com/{slug}-jobs?daterange={days}&page={page}"
    # 使用平台预设的上一级范围，再按任务实际时长核实发布日期。
    window = {1: 24, 336: 720}.get(plan.hours, plan.hours)
    query = dict(keywords=keyword, location="Hong Kong", f_AL="true", sortBy="DD",
                 f_TPR=f"r{window * 3600}", start=str(25 * (page - 1)))
    if selected:
        query["currentJobId"] = selected
    return "https://www.linkedin.com/jobs/search-results/?" + urlencode(query)


def same_search(expected: str, actual: str) -> bool:
    """允许平台自动选中首条及附加追踪参数，拒绝落在其他关键词或分页。"""
    before, after = urlsplit(expected), urlsplit(actual)
    if (after.scheme, after.netloc, after.path.rstrip("/")) != (before.scheme, before.netloc, before.path.rstrip("/")):
        return False
    params = parse_qs(after.query, keep_blank_values=True)
    if before.hostname == "hk.jobsdb.com":
        # JobsDB 会移除首页的 page=1。显式空值、重复页码和后续页仍需严格匹配。
        params.setdefault("page", ["1"])
    # 已登录的搜索页可能清掉默认 location，只放行省略，不接受换成其他地点。
    params.setdefault("location", ["Hong Kong"])
    return all(params.get(k, ["0"] if k == "start" else []) == v
               for k, v in parse_qs(before.query).items())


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
