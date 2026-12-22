"""在已确认答案之外，仅处理可从本地履历直接核对的技能和经验题。"""
from functools import lru_cache
from pathlib import Path
import re

from src.preparation.matching import contains, cv_facts, read_mapping


# 词表用于精确匹配，不能把 JavaScript 算作 Java，或把 Node.js 当作 TypeScript。
SKILLS = (
    "Python", "Java", "JavaScript", "TypeScript", "Node.js", "SQL", "C++", "C#", "Go",
    "MongoDB", "Firebase", "PyTorch", "WebSocket", "MCP", "LLM", "NLP", "LSTM", "Graph Neural Networks",
    "Web scraping", "Computer Vision", "Data preprocessing", "Machine Learning", "TensorFlow",
    "Docker", "Git", "Kubernetes", "CI/CD", "React", "Vue", "PostgreSQL", "Azure", "AWS",
)
ALIASES = {"nodejs": "node.js", "javascirpt": "javascript",
           "llms": "llm", "gnn": "graph neural networks", "natural language processing": "nlp",
           "large language models": "llm", "ml": "machine learning", "golang": "go"}
YEAR_QUESTION = re.compile(
    r"how many years['’]?(?: of)? (?:experience (?:do you have )?(?:as (?:an? )?|in |with )(.+?)"
    r"|(.+?) experience do you have)\??$", re.I,
)


@lru_cache(maxsize=1)
def evidence() -> tuple[set[str], dict[str, int]]:
    profile = read_mapping(Path("env/plain_text_resume.yaml"))
    texts = [fact.text for fact in cv_facts(profile)]
    for exp in profile["experience_details"]:
        texts.extend(exp.get("skills_acquired", []))
    # 只使用本地文件中的技术词，不把候选人技能写死在代码里。
    from pypdf import PdfReader
    from src.utils.strings import DOCUMENT_STYLE
    for style in ("A", "B"):
        pdf = Path("document_folder") / (DOCUMENT_STYLE[style][0] + ".pdf")
        if pdf.is_file():
            texts.extend(page.extract_text() for page in PdfReader(pdf).pages)
    skills: set[str] = set()
    for term in (*SKILLS, *ALIASES):
        if term == "Go":
            if any(re.search(r"\bGo (?:language|programming)\b", text) for text in texts):
                skills.add("go")
            continue
        if any(contains(text, term) for text in texts):
            skills.add(ALIASES.get(term.casefold(), term.casefold()))
    if skills.intersection({"graph neural networks", "lstm"}):
        skills.add("machine learning")
    return skills, months_by_topic(profile["experience_details"])


def months_by_topic(experience: list[dict]) -> dict[str, int]:
    periods: dict[str, set[int]] = {}
    for exp in experience:
        match = re.fullmatch(r"(\d\d)/(\d{4})\s*-\s*(\d\d)/(\d{4})", exp["employment_period"])
        if not match:
            continue
        m1, y1, m2, y2 = map(int, match.groups())
        # 仅使用起止月份之间的时长，不按完整结束月进位。
        if not (1 <= m1 <= 12 and 1 <= m2 <= 12):
            continue
        months = range(12 * y1 + m1, 12 * y2 + m2)
        title = exp["position"].lower().removesuffix(" intern")
        topics = {title}
        skills = " ".join(exp.get("skills_acquired", [])).lower()
        if title.endswith("software engineer"):
            topics.add("a software development role")
        if title == "ai engineer" or any(k in skills for k in (
                "graph neural networks", "llm fine-tuning", "llm integration", "machine learning")):
            topics.update({"ai engineering", "artificial intelligence engineering"})
        if title == "ai engineer":
            topics.add("artificial intelligence engineer")
        for topic in topics:
            periods.setdefault(topic, set()).update(months)
    return {key: len(value) for key, value in periods.items()}


def duration_choice(months: int, options: list[str]) -> str | None:
    if months <= 0:
        return None
    years = months // 12
    supported = []
    for option in options:
        label = option.casefold().strip()
        if years == 0 and label in {"less than 1 year", "less than a year", "< 1 year", "under 1 year"}:
            return option
        match = re.fullmatch(r"(\d+)(?:\s*[-–]\s*(\d+)|(\+))? years?", label)
        if match:
            low = int(match[1])
            if low <= years and (match[3] or years <= int(match[2] or low)):
                supported.append((low, option))
    return max(supported)[1] if supported else None


def monthly_salary(question: str, preferences: dict) -> str | None:
    """香港月薪单项题只发送金额；拒绝年薪、其他币种和复合问题。"""
    if preferences.get("currency") != "HKD":
        return None
    prompt = " ".join(question.casefold().split()).strip("* ?.:")
    match = re.fullmatch(
        r"(?:(?:would|could|can) you (?:please )?(?:indicate|provide|state|share) |"
        r"please (?:indicate|provide|state|share) |what(?: is|'s) )?"
        r"(?:your )?(expected|desired|current|present) monthly (?:basic )?salary"
        r"(?: (?:in hkd|hkd|\(hkd\)))?", prompt,
    )
    if not match:
        return None
    key = "expected" if match[1] in {"expected", "desired"} else "current"
    amount = preferences.get(key + "_monthly_salary")
    return str(amount) if type(amount) is int and amount >= 0 else None


def supported_answer(question: str, options: list[str], kind: str) -> str | list[str] | None:
    """只在含义和控件类型都明确时补全，不覆盖用户已确认的答案。"""
    prompt = " ".join(question.casefold().split())
    if kind not in {"radio", "select", "checkbox", "number"}:
        return None
    skills, periods = evidence()
    years = YEAR_QUESTION.fullmatch(prompt)
    if years and kind != "checkbox":
        topic = years[1] or years[2]
        months = periods.get(topic, 0)
        if kind == "number":
            return str(months // 12) if months >= 12 else None
        return duration_choice(months, options)

    def known(value: str) -> bool:
        term = value.casefold().strip()
        return ALIASES.get(term, term) in skills

    if kind == "checkbox" and re.fullmatch(
        r"which of the following (?:programming languages|technologies|tools|frameworks|skills|databases)"
        r" (?:have you used|do you have experience (?:with|using|in)|are you familiar with)\??", prompt,
    ):
        return [opt for opt in options if known(opt)] or None
    direct = re.fullmatch(r"do you have (?:experience (?:using|with|in) (.+?)|(.+?) experience)\??", prompt)
    if direct and kind in {"radio", "select"} and known(direct[1] or direct[2]):
        return next((opt for opt in options if opt.casefold() == "yes"), None)
    return None
