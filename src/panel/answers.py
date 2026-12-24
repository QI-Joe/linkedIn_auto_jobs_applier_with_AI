"""在已确认答案之外，仅处理可从本地履历直接核对的技能和经验题。"""
from datetime import date
from pathlib import Path
import re

from src.panel.experience import (ROLE_ALIASES, Request, build_records, canonical_topic,
                                  duration_answer, duration_choice, experience_request)
from src.preparation.matching import contains, read_mapping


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


def evidence(profile: dict | None = None) -> tuple[set[str], dict[str, int]]:
    """同一个岗位只读传入的履历快照，不混入其他版本的 PDF。"""
    if profile is None:
        profile = read_mapping(Path("env/plain_text_resume.yaml"))
    today = date.today()
    texts = [row.summary for row in build_records(profile, today)]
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
    # 用户选择按相关经历答题。具体工具不能从近似工具推断，领域可以由实例证明。
    if profile.get("application_preferences", {}).get("infer_related_skills") is True:
        domains = {
            "deep learning": ("lstm", "graph neural networks", "pytorch", "tensorflow"),
            "generative ai": ("llm",), "nosql": ("mongodb",),
            "database development": ("sql", "mongodb"),
            "artificial intelligence": ("machine learning", "llm", "nlp", "computer vision"),
        }
        for domain, terms in domains.items():
            if skills.intersection(terms):
                skills.add(domain)
        if profile.get("confirmed_answers", {}).get("Do you have experience using REST APIs?") == "Yes":
            skills.update({"rest apis", "restful apis", "rest api", "restful api", "apis"})
    periods = months_by_topic(profile.get("experience_details", []), today)
    if profile.get("application_preferences", {}).get("infer_related_skills") is True:
        # 领域依赖实际交付证据。不能仅凭工程师职称推算系统设计或产品开发年限。
        related: dict[str, set[int]] = {}
        for row in build_records(profile, today):
            if not row.months or row.category == "project":
                continue
            systems = re.search(r"\b(?:systems? architecture|distributed systems?|message queues)\b", row.duties, re.I)
            shipped = re.search(r"\b(?:integrat\w+|deployed|implemented)\b", row.duties, re.I)
            app = re.search(r"\b(?:application|app|platform|backend|software)\b", row.duties, re.I)
            # Analyst Programmer 涵盖系统分析和应用编程。需在同一段工作中同时
            # 有应用设计或重构、代码交付证据，不能把单独的研究或数据分析算入。
            development = re.search(r"\b(?:built|developed|implemented|restructured|refactored)\b",
                                    row.duties, re.I)
            design = re.search(r"\b(?:architectur\w*|systems? analysis|system design|requirements analysis)\b",
                               row.duties, re.I)
            if app and development and row.category in {"work", "full-time", "internship"}:
                related.setdefault("application development", set()).update(row.months)
                if design and shipped:
                    related.setdefault("analyst programmer", set()).update(row.months)
            if systems and shipped and app:
                related.setdefault("systems engineering", set()).update(row.months)
            if shipped and app:
                related.setdefault("software implementation", set()).update(row.months)
                if re.search(r"\b(?:built|developed|restructured)\b", row.duties, re.I):
                    skills.add("product engineering")
        for topic, months in related.items():
            periods.setdefault(topic, len(months))
    return skills, periods


def months_by_topic(experience: list[dict], today: date | None = None) -> dict[str, int]:
    """职位题只计算有日期的工作经历，按自然月份去重，排除项目。"""
    periods: dict[str, set[int]] = {}
    for row in build_records({"experience_details": experience}, today or date.today()):
        if not row.months or not row.position:
            continue
        title = row.position.casefold().removesuffix(" intern")
        topics = {title}
        # 只有实际的全栈职称计入年限，单独做后端的月份不能相加。
        if re.fullmatch(r"full[ -]stack (?:software )?(?:developer|engineer)", title):
            topics.update({"full stack developer", "full-stack developer", "full stack engineer",
                           "full-stack engineer", "full stack development", "full-stack development"})
        if re.search(r"\bengineer(?:ing)?\b", title):
            topics.add("engineering")
        if re.search(r"\bback[ -]?end (?:engineering|engineer|development|developer)\b",
                     " ".join([row.position, row.skills, row.duties]), re.I):
            topics.update({"backend engineer", "back-end engineer", "backend engineering", "backend development"})
        if (canonical_topic(title) == "software engineering" or "backend engineer" in topics
                or re.search(r"\bsoftware (?:development )?(?:engineer|engineering|developer)\b", title)):
            topics.update(ROLE_ALIASES["software engineering"])
        if canonical_topic(title) == "ai engineering":
            topics.update(ROLE_ALIASES["ai engineering"])
        if "ai engineer" in topics or any(contains(row.skills, k) for k in (
                "graph neural networks", "llm fine-tuning", "llm integration", "machine learning")):
            topics.update(ROLE_ALIASES["ai"])
        for topic in topics:
            periods.setdefault(topic, set()).update(row.months)
            if row.category in {"work", "full-time"}:
                periods.setdefault("professional " + topic, set()).update(row.months)
            if row.category == "full-time":
                periods.setdefault("full-time " + topic, set()).update(row.months)
    return {key: len(value) for key, value in periods.items()}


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


def answer_duration(request: Request, options: list[str], kind: str, *,
                    profile: dict | None = None) -> str | None:
    """模型可以归一题目，年数和选项始终由本地资料确定。"""
    if not isinstance(request.topic, str) or request.scope not in ("work", "general", "professional", "full-time"):
        return None
    if request.threshold is not None and (type(request.threshold) is not int or request.threshold < 1):
        return None
    topic = canonical_topic(request.topic)
    if not topic:
        return None
    if request.scope in {"work", "general"} and profile is not None:
        # 本人确认的领域年限可涵盖校内实习，优先于仅按职称推算的月份。
        years = profile.get("application_preferences", {}).get("skill_years", {})
        confirmed = {value for key, value in years.items() if isinstance(key, str)
                     and canonical_topic(key) == topic and type(value) is int and value >= 0}
        if len(confirmed) > 1:
            return None
        if confirmed:
            value = confirmed.pop()
            if request.threshold is not None and value < request.threshold and kind in {"radio", "select"}:
                return next((o for o in options if o.casefold() in {"no", "否"}), None)
            if value == 0 and request.threshold is None and kind in {"text", "number"}:
                return "0"
            return duration_answer(request, value * 12, kind, options)
    if request.scope in {"professional", "full-time"}:
        topic = request.scope + " " + topic
    _, periods = evidence(profile)
    months = periods.get(topic)
    if months is None:
        return None
    return duration_answer(request, months, kind, options)


def supported_answer(question: str, options: list[str], kind: str, *, profile: dict | None = None) -> str | list[str] | None:
    """只在含义和控件类型都明确时补全，不覆盖用户已确认的答案。"""
    prompt = " ".join(question.casefold().split()).strip(" *")
    request = experience_request(prompt)
    if request and kind != "checkbox":
        return answer_duration(request, options, kind, profile=profile)
    if kind not in {"radio", "select", "checkbox"}:
        return None
    skills, _ = evidence(profile)

    def known(value: str) -> bool:
        term = value.casefold().strip()
        return ALIASES.get(term, term) in skills

    if kind == "checkbox" and re.fullmatch(
        r"which of the following (?:programming languages|technologies|tools|frameworks|skills|databases)"
        r" (?:have you used|do you have experience (?:with|using|in)|are you familiar with)\??", prompt,
    ):
        return [opt for opt in options if known(opt)] or None
    direct = re.fullmatch(r"do you have (?:experience (?:using|with|in) (.+?)|(.+?) experience)\??", prompt)
    if direct and kind in {"radio", "select"}:
        term = direct[1] or direct[2]
        if known(term):
            return next((opt for opt in options if opt.casefold() == "yes"), None)
        # 只在已知技术词表内使用缺省否定。签证、执照、雇佣关系等不能推断。
        if (skills and profile and profile.get("application_preferences", {}).get("infer_related_skills") is True
                and term.casefold() in {s.casefold() for s in SKILLS}):
            return next((opt for opt in options if opt.casefold() == "no"), None)
    return None
