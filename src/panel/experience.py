"""提供脱敏履历及各记录日期，不根据职位或技能推算工龄。"""
from dataclasses import dataclass
from datetime import date
import re


@dataclass(frozen=True)
class Record:
    summary: str
    months: frozenset[int]
    category: str
    position: str
    duties: str = ""
    skills: str = ""
    answer_topics: tuple[str, ...] = ()


# 只读取任务、技术及职位类型，不把姓名、公司、联系人、原始链接交给模型。
SENSITIVE = re.compile(
    r"@|https?://|www\.|(?:\d[ ()+-]*){7}|salary|income|phone|email|passport|address|"
    r"visa|contact|mentor|project leader|薪资|电话|電話|邮箱|聯絡|ignore previous|system prompt", re.I)


def safe(value: object) -> str:
    if not isinstance(value, str) or SENSITIVE.search(value):
        return ""
    return " ".join(value.split())[:250]


def period(value: str, today: date) -> frozenset[int]:
    if not isinstance(value, str):
        return frozenset()
    match = re.fullmatch(r"(\d{1,2})/(\d{4})\s*[-–]\s*(?:(\d{1,2})/(\d{4})|now|present|current)",
                         value.strip(), re.I)
    if not match:
        return frozenset()
    start, year = int(match[1]), int(match[2])
    end = int(match[3]) if match[3] else today.month
    end_year = int(match[4]) if match[4] else today.year
    if not (1 <= start <= 12 and 1 <= end <= 12 and 1900 <= year <= end_year):
        return frozenset()
    # 相同月份只计算一次。结束月未满，不提前算入。
    last = min(end_year * 12 + end, today.year * 12 + today.month)
    return frozenset(range(year * 12 + start, last))


def build_records(profile: dict, today: date) -> list[Record]:
    rows = []
    for item in profile.get("experience_details", []):
        title = safe(item.get("position"))
        category = "work"
        if re.search(r"\bintern(ship)?\b", title, re.I):
            category = "internship"
        elif re.search(r"(student|research) assistant", title, re.I):
            category = "research"
        if item.get("employment_type") == "full-time" and category != "internship":
            category = "full-time"
        parts = [title]
        for entry in item.get("key_responsibilities", []):
            for value in (entry.values() if isinstance(entry, dict) else [entry]):
                parts.append(safe(value))
        duties = " | ".join(filter(None, parts[1:]))
        skills = " | ".join(filter(None, (safe(skill) for skill in item.get("skills_acquired", []))))
        parts.append(skills)
        summary = " | ".join(filter(None, parts))
        if summary:
            # 标注属于同一条履历，不另外增加一段时间。
            topics = tuple(item.get("answer_topics", ()))
            rows.append(Record(summary[:1400] if topics else summary[:900],
                               period(item.get("employment_period", ""), today),
                               category, title, duties, skills, topics))
    for item in profile.get("projects", []):
        description = safe(item.get("description"))
        if description:
            rows.append(Record("Project: " + description, period(item.get("period", ""), today), "project", ""))
    if profile.get("answer_policy") == "broad":
        for item in profile.get("coursework", []):
            detail = safe(item.get("description"))
            if detail:
                rows.append(Record("Coursework: " + detail, period(item.get("period", ""), today),
                                   "coursework", "", detail))
    return rows
