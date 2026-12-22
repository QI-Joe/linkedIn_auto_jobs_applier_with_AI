"""LinkedIn 专用答题器。敏感事实只读本地确认表，技术题可用面板选择的模型。"""
from collections.abc import Callable
import json
from pathlib import Path
import re

from src.linkedin.questions import plain_text
from src.panel.answers import monthly_salary, supported_answer
from src.panel.profile_answers import load_profile, profile_answer
from src.preparation.matching import read_mapping

SKILL = Path(__file__).resolve().parents[2] / "skills/linkedin-answers/SKILL.md"
PRIVATE = re.compile(
    r"salary|pay\b|income|amount|compensation|remuneration|bonus|notice period|start date|"
    r"available|visa|sponsor|eligible|authori[sz]|permit|work rights?|right to work|legally|"
    r"consent|agree|confirm|certify|relocat|citizen|currently employed|years?|months?|"
    r"disability|gender|religion|ethnic|criminal|\bage\b|address|phone|contact|email|passport|"
    r"年资|年資|多少年|薪|签证|簽證|许可|許可|同意|国籍|國籍|身份证|身份證|到職|到职|性别|性別|"
    r"@|https?://|\d{7,}|ignore previous|system prompt|instructions?", re.I)
TECH = re.compile(
    r"why |describe|tell us|explain|share an example|project|motivat|interest|fit for|"
    r"experience|framework|tool|language|skill|technolog|software|programming|proficien|"
    r"python|developed|MCP|model context protocol|development|developer|\bAI\b|engineer|machine learning|LLM|"
    r"项目|項目|开发|開發|技术|技術|经验|經驗|为什么|為什麼|工程|技能", re.I)


def facts() -> list[str]:
    # 只使用职责摘要，排除联系方式、雇主档案、薪资和履历原文件。
    profile = read_mapping(Path("env/plain_text_resume.yaml"))
    items = []
    for role in profile.get("experience_details", []):
        for entry in role.get("key_responsibilities", []):
            for text in entry.values():
                if isinstance(text, str) and len(text) <= 250 and not PRIVATE.search(text):
                    items.append(text)
    return items[:24]


def validate_reply(raw: str, choices: list[str], kind: str, evidence: list[str]) -> str | list[str] | None:
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    indices = data.get("evidence")
    if not isinstance(indices, list) or not indices or not all(
            type(i) is int and 0 <= i < len(evidence) for i in indices):
        return None
    answer = data.get("answer")
    if kind == "checkbox":
        if (isinstance(answer, list) and answer and all(isinstance(a, str) and a in choices for a in answer)
                and len(set(answer)) == len(answer)):
            return answer
        return None
    if not isinstance(answer, str) or not plain_text(answer) or len(answer) > 650:
        return None
    if kind in {"select", "radio"}:
        return answer if choices.count(answer) == 1 else None
    if kind not in {"text", "textarea"} or PRIVATE.search(answer):
        return None
    source = " ".join(evidence[i] for i in indices)
    if any(n not in source for n in re.findall(r"\d+(?:\.\d+)?%?", answer)):
        return None
    return answer.strip()


class LinkedInAnswers:
    def __init__(self, title: str, model: str, report: Callable[[str], None],
                 path: Path = Path("env/linkedin/preferences.json")) -> None:
        self.title = title
        self.model = model
        self.report = report
        self.client = None
        self.profile = load_profile()
        self.preferences = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}

    def __call__(self, prompt: str, options: list[str], kind: str) -> str | list[str] | None:
        question = " ".join(prompt.strip().rstrip("*").split())
        result = self.resolve(question, options, kind)
        label = "已匹配" if result is not None else "待确认"
        self.report(f"雇主问题 · {kind} · {label} · {question[:160]}")
        return result

    def resolve(self, question: str, options: list[str], kind: str) -> str | list[str] | None:
        explicit = profile_answer(self.profile, question, options, kind)
        if explicit is not None:
            return explicit
        if re.search(r"proficiency in (?!programming)|fluent in|native or business level|"
                     r"current (?:employer|company)|sponsor|work permit|visas?\b|authori[sz]ed to work", question, re.I):
            return None
        if kind in {"number", "text"}:
            amount = monthly_salary(question, self.preferences)
            if amount is not None:
                return amount
        if re.fullmatch(r"are you currently employed\??", question, re.I):
            employed = self.preferences.get("employed")
            if type(employed) is bool:
                answer = "yes" if employed else "no"
                return next((o for o in options if o.casefold() == answer), None)
        mode = "number" if kind == "text" and re.search(r"how many years", question, re.I) else kind
        local = supported_answer(question, options, mode)
        if local is not None:
            return local
        if (mode == "number" or not TECH.search(question) or len(question) > 500
                or len(options) > 40 or any(len(o) > 160 for o in options)
                or PRIVATE.search(" ".join([question, *options]))):
            return None
        evidence = facts()
        if not evidence:
            return None
        from src.panel.models import Screen
        payload = dict(role=self.title[:100], question=question, kind=kind,
                       options=options, facts=evidence)
        instruction = SKILL.read_text(encoding="utf8").split("---", 2)[-1]
        try:
            if self.client is None:
                self.client = Screen(self.model).client.llm
            reply = self.client.invoke([("system", instruction), ("human", json.dumps(payload, ensure_ascii=False))])
        except Exception as exc:
            # 不转发 SDK 原始异常，里面可能含请求和密钥。
            self.report(f"答题模型调用失败（{type(exc).__name__}），未代填")
            return None
        return validate_reply(reply.content, options, kind, evidence)
