"""履历证据和时间计算。只让模型判断关联性，数字由本机计算。"""
from dataclasses import dataclass
from datetime import date
import re

from src.preparation.matching import contains


@dataclass(frozen=True)
class Record:
    summary: str
    months: frozenset[int]
    category: str
    position: str
    duties: str = ""
    skills: str = ""


@dataclass(frozen=True)
class Request:
    topic: str
    scope: str
    threshold: int | None = None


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
            rows.append(Record(summary[:900], period(item.get("employment_period", ""), today),
                               category, title, duties, skills))
    for item in profile.get("projects", []):
        description = safe(item.get("description"))
        if description:
            rows.append(Record("Project: " + description, period(item.get("period", ""), today), "project", ""))
    return rows


# 同一职业的职位名和领域名共用工龄。宽泛 AI 仍可包含研究与建模经历。
ROLE_ALIASES = {
    "ai engineering": ("ai engineer", "ai engineering", "artificial intelligence engineer",
                       "artificial intelligence engineering", "人工智能工程师", "人工智能工程師", "ai工程师", "ai工程師"),
    "software engineering": ("software engineer", "software engineering", "software developer",
                             "software development", "software development engineer", "sde",
                             "software development role", "a software development role", "软件工程师", "軟件工程師"),
    "backend engineering": ("backend engineer", "backend engineering", "back-end engineer",
                            "backend developer", "back-end developer", "back end developer", "backend development"),
    "systems engineering": ("systems engineer", "systems engineering"),
    "software implementation": ("software implementation", "software implementation engineer"),
    "ai": ("ai", "artificial intelligence", "人工智能"),
    "machine learning": ("ml", "machine learning"),
}
TOPIC_BY_ALIAS = {alias: topic for topic, aliases in ROLE_ALIASES.items() for alias in aliases}


def canonical_topic(value: str) -> str:
    """只合并等价名称，保留特定行业、工具和其他限定语。"""
    value = " ".join(value.casefold().split()).removesuffix(" (programming language)")
    value = value.replace("artificial intelligence (ai)", "ai").replace("machine learning (ml)", "machine learning")
    return TOPIC_BY_ALIAS.get(value, value)


def experience_request(question: str) -> Request | None:
    text = " ".join(question.casefold().split()).strip(" *?？.").replace("‑", "-")
    chinese = re.fullmatch(r"[您你]有(?:多少|几|幾)年(.+?)(?:的)?(?:相关|相關)?(?:经验|經驗)", text)
    if chinese and chinese[1] in TOPIC_BY_ALIAS:
        return Request(canonical_topic(chinese[1]), "general", None)
    match = re.fullmatch(
        r"(?:how many years['’]?|do you (?:currently )?have (?:at least )?(\d{1,2})\+? years?['’]?)"
        r"(?: of)? (.+)", text)
    if not match:
        return None
    # 两站分别会把领域放在 experience 前，或 as a / with 后。
    body = re.sub(r"\bdo you (?:currently )?have\b", "", match[2], count=1)
    parts = re.split(r"\bexperience\b", body)
    if len(parts) != 2:
        return None
    before, after = (part.strip() for part in parts)
    if after:
        subject = re.fullmatch(r"(?:as (?:an? )?|in |with |using )(.+)", after)
        if not subject:
            return None
        after = subject[1]
    body = " ".join(filter(None, (before, after)))
    # “work experience as a full-time SDE” 必须采用更严格的全职范围。
    body = body.replace("full time ", "full-time ")
    qualifiers = set()
    words = body.split()
    while words and words[0] in {"work", "professional", "full-time"}:
        qualifiers.add(words.pop(0))
    if words and words[-1] == "work":
        qualifiers.add(words.pop())
    scope = next((key for key in ("full-time", "professional", "work") if key in qualifiers), "general")
    body = " ".join(words)
    topic = canonical_topic(body)
    if not re.fullmatch(r"[\w +#()./-]{1,80}", topic):
        return None
    return Request(topic, scope, int(match[1]) if match[1] else None)


# 对宽领域允许职责证据。具体工具必须在所选经历中出现，不能从相邻技术外推。
ML = ("machine learning", "deep learning", "graph neural networks", "lstm",
      "llm fine-tuning", "fine-tuned", "reinforcement learning", "trained models")
AI = ML + ("ai", "llms", "llm", "nlp", "computer vision")
ENGINEERING = ("engineer", "engineering", "backend", "full-stack", "implemented", "developed",
               "built", "engineered", "optimized python", "automated web scraping")
TOPICS = {"engineering": ENGINEERING, "software engineering": ENGINEERING,
          "machine learning": ML, "ai": AI, "ai engineering": AI,
          "artificial intelligence engineering": AI}


def eligible(request: Request, row: Record) -> bool:
    if not row.months or (row.category == "project" and request.scope != "general"):
        return False
    if request.scope == "full-time" and row.category != "full-time":
        return False
    if request.scope == "professional" and row.category not in {"work", "full-time"}:
        return False
    terms = TOPICS.get(request.topic, (request.topic,))
    return any(contains(row.summary, term) for term in terms)


def corroborated(request: Request, row: Record) -> bool:
    """保留职位名称或职责 + 技能双重明确的领域经历，避免模型漏选。"""
    if not eligible(request, row):
        return False
    topic = request.topic
    if topic in {"engineering", "software engineering"}:
        if contains(row.position, "software engineer"):
            return True
        return topic == "engineering" and any(contains(row.position, t) for t in ("engineer", "engineering"))
    if topic not in {"ai", "machine learning"}:
        return False
    # 仅调用模型接口可以证明 AI 应用经验，不能自动算作机器学习训练。
    core = ("graph neural networks", "lstm", "machine learning", "deep learning", "reinforcement learning")
    same = any(contains(row.skills, concept) and contains(row.duties, concept) for concept in core)
    tuned = contains(row.skills, "llm fine-tuning") and contains(row.duties, "fine-tuned")
    integrated = (topic == "ai" and contains(row.skills, "llm integration")
                  and contains(row.duties, "integrating llms"))
    return same or tuned or integrated


def select_months(request: Request, rows: list[Record], selected: object) -> int | None:
    if not isinstance(selected, list) or not selected:
        return None
    months: set[int] = set()
    seen = set()
    for i in selected:
        if type(i) is not int or i in seen or not 0 <= i < len(rows) or not eligible(request, rows[i]):
            return None
        seen.add(i)
        months.update(rows[i].months)
    return len(months)


def duration_choice(months: int, options: list[str]) -> str | None:
    if months <= 0:
        return None
    years = months // 12
    supported = []
    for option in options:
        label = option.casefold().strip()
        if years == 0 and label in {"less than 1 year", "less than a year", "< 1 year", "under 1 year"}:
            return option
        match = re.fullmatch(r"(\d+)(?:\s*(?:[-–]|to)\s*(\d+)|(\+))? years?", label)
        if match:
            low = int(match[1])
            if low <= years and (match[3] or years <= int(match[2] or low)):
                supported.append((low, option))
        above = re.fullmatch(r"more than (\d+) years?", label)
        if above and months > int(above[1]) * 12:
            supported.append((int(above[1]), option))
    return max(supported)[1] if supported else None


def duration_answer(request: Request, months: int, kind: str, options: list[str]) -> str | None:
    if request.threshold is not None:
        # 经历不全时不能据此声称没有相关经验。
        if kind not in {"radio", "select"} or months < request.threshold * 12:
            return None
        return next((o for o in options if o.casefold() in {"yes", "是"}), None)
    if kind in {"radio", "select"}:
        return duration_choice(months, options)
    if kind in {"number", "text"} and months > 0:
        return str(months // 12)
    return None
