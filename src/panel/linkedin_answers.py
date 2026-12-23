"""LinkedIn 专用答题器。敏感事实只读本地确认表，技术题可用面板选择的模型。"""
from collections.abc import Callable
from datetime import date
import json
from pathlib import Path
import re

from src.linkedin.questions import plain_text
from src.linkedin.field_spec import FieldResolver, FieldSpec, normalize_prompt
from src.panel.answers import monthly_salary, supported_answer
from src.panel.experience import (Request, build_records, corroborated, duration_answer, eligible,
                                  experience_request, select_months, supplement)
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
# 其余题目按控件约束回答，无需命中固定技术关键词。
LOCAL_ONLY = re.compile(
    r"\b(?:name|employer|employed|employment|degree|university|school|medal|olympiad|nationality|"
    r"residence|location|website|linkedin|url|github|dob|birth|signature|declare|willing|schedule|"
    r"references?|identity|pronouns?|marital|veteran|conviction|authorization|citizenship|attest)\b|"
    r"proficiency in (?!programming)|fluent in|native or business level|"
    r"姓名|姓名拼音|身份证|身份證|學歷|学历|雇主|婚姻|居住|电话|電話|同意|愿意|願意|意愿|意願|声明|聲明", re.I)


def preferred_name(question: str, profile: dict) -> str | None:
    text = question.casefold().strip(" *?:：")
    text = re.sub(r"^(?:please (?:enter|provide) |what is )?(?:your )?", "", text)
    english = bool(re.search(r"\b(?:english|latin|romanized|pinyin)\b|英文|拼音", text))
    text = re.sub(r"[(（]?(?:english|latin|romanized|pinyin|chinese|in english|in chinese|中文|英文|拼音)[)）]?", "", text).strip()
    text = re.sub(r"^(?:legal|preferred) ", "", text)
    key = "english_name" if english else "name"
    data = profile.get(key, {})
    family, given = data.get("family"), data.get("given")
    if not family or not given:
        return None
    if text in {"first name", "given name", "given names", "名", "名字"}:
        return given
    if text in {"last name", "family name", "surname", "姓", "姓氏"}:
        return family
    if text in {"name", "full name", "姓名", "全名"}:
        return f"{given} {family}" if english else family + given
    return None

def facts() -> list[str]:
    """技术题保留角色、具体成果和项目，不能把不相干项目拼成一份工作。"""
    profile = read_mapping(Path("env/plain_text_resume.yaml"))
    return [row.summary for row in build_records(profile, date.today())]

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


class LinkedInAnswers(FieldResolver):
    def __init__(self, title: str, model: str, report: Callable[[str], None],
                 path: Path = Path("env/linkedin/preferences.json"), *,
                 audit: Callable[[FieldSpec, str], None] | None = None) -> None:
        self.audit = audit
        self.title = title
        self.model = model
        self.report = report
        self.client = None
        self.profile = load_profile()
        self.preferences = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
        extra = supplement(path.with_name("experience.json"))
        self.extra = build_records(extra, date.today())
        profile_path = path.parent.parent / "plain_text_resume.yaml"
        base = read_mapping(profile_path) if profile_path.is_file() else {}
        self.records = self.extra + build_records(base, date.today())

    def __call__(self, prompt: str, options: list[str], kind: str) -> str | list[str] | None:
        return self.answer_field(FieldSpec(prompt, kind, options))

    def record(self, spec: FieldSpec, outcome: str) -> None:
        if self.audit:
            self.audit(spec, outcome)

    def answer_field(self, spec: FieldSpec) -> str | list[str] | None:
        question = normalize_prompt(" ".join(spec.title.strip().rstrip("*").split()))
        result = self.resolve(question, spec.options, spec.kind, spec)
        if isinstance(result, str) and not spec.accepts_text(result):
            result = None
        label = "已匹配" if result is not None else "未匹配"
        self.report(f"雇主问题 · {spec.kind} · {label} · {question[:160]}")
        return result

    def confirmed_field(self, question: str, options: list[str], kind: str) -> str | None:
        """跨岗位复用用户明确提供的事实。限定题型、完整题干和选项，不套用相近技术。"""
        text = question.casefold().replace("’", "'").strip("* ?.")
        if kind == "text":
            name = preferred_name(question, self.preferences)
            if name:
                return name
            if re.fullmatch(r"(?:what is (?:the name of )?your )?current (?:employer(?:/company)?|company)(?: name)?", text):
                return self.preferences.get("current_employer")
        if kind not in {"select", "radio"}:
            return None
        employer = re.fullmatch(r"have you ever been employed (?:at|by) (.+?)(?: before)?", text)
        if employer:
            from src.panel.profile_answers import yes_no
            return yes_no(self.preferences.get("prior_employers", {}).get(employer[1]), options)
        language = re.fullmatch(r"what is your level of proficiency in ([a-z ]+)", text)
        if language:
            level = self.preferences.get("language_levels", {}).get(language[1])
            if isinstance(level, str):
                localized = {"professional": {"专业", "專業", "专业工作水平", "專業工作水平"},
                             "native or bilingual": {"母语或双语", "母語或雙語"}}
                synonyms = localized.get(level.casefold(), set()) | {level.casefold()}
                matches = [o for o in options if o.casefold() in synonyms]
                return matches[0] if len(matches) == 1 else None
        degree = re.fullmatch(
            r"have you completed the following level of education: (bachelor|master)'s degree", text)
        if degree:
            for item in self.profile.get("education_details", []):
                year = item.get("year_of_completion")
                name = str(item.get("education_level", "")).casefold()
                if (type(year) is int and 1900 <= year < date.today().year
                        and name.startswith(degree[1] + " of ")
                        and not re.search(r"expected|in progress|candidate", name)):
                    return next((o for o in options if o.casefold() == "yes"), None)
        return None

    def ask(self, payload: dict) -> str | None:
        from src.panel.models import Screen
        instruction = SKILL.read_text(encoding="utf8").split("---", 2)[-1]
        try:
            if self.client is None:
                self.client = Screen(self.model).client.llm
            reply = self.client.invoke([("system", instruction), ("human", json.dumps(payload, ensure_ascii=False))])
        except Exception as exc:
            self.report(f"答题模型调用失败（{type(exc).__name__}），未代填")
            return None
        return reply.content if isinstance(reply.content, str) else None

    def experience(self, request: Request, spec: FieldSpec) -> str | None:
        # 用户直接确认的技能年数优先。普通技能经验不能替代明确要求的全职经历。
        years = self.preferences.get("skill_years", {}).get(request.topic)
        if request.scope in {"work", "general"} and type(years) is int and years >= 0:
            if years == 0 and request.threshold is None and spec.kind in {"text", "number"}:
                return "0"
            return duration_answer(request, years * 12, spec.kind, spec.options)
        if LOCAL_ONLY.search(request.topic) or PRIVATE.search(request.topic):
            return None
        selected = [i for i, row in enumerate(self.records) if corroborated(request, row)]
        candidates = [{"id": i, "category": row.category, "summary": row.summary}
                      for i, row in enumerate(self.records) if i not in selected and eligible(request, row)]
        if candidates:
            raw = self.ask(dict(mode="experience", topic=request.topic, scope=request.scope, records=candidates))
            try:
                data = json.loads(raw or "{}")
            except ValueError:
                data = {}
            if isinstance(data, dict) and set(data) == {"experience"}:
                additional = data["experience"]
                if select_months(request, self.records, additional) and not set(selected).intersection(additional):
                    selected.extend(additional)
        months = select_months(request, self.records, selected)
        if months is None:
            return None
        self.report(f"经历核对 · {request.topic} · {len(selected)} 段，合并后 {months} 个月")
        return duration_answer(request, months, spec.kind, spec.options)

    def resolve(self, question: str, options: list[str], kind: str, spec: FieldSpec) -> str | list[str] | None:
        confirmed = self.confirmed_field(question, options, kind)
        if confirmed is not None:
            return confirmed
        request = experience_request(question)
        if request:
            result = self.experience(request, spec)
            if result is not None or request.scope in {"full-time", "professional"} or request.threshold is not None:
                return result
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
        if (mode in {"number", "url"} or spec.format == "digits_only" or LOCAL_ONLY.search(question)
                or len(question) > 500
                or len(options) > 40 or any(len(o) > 160 for o in options)
                or PRIVATE.search(" ".join([question, *options]))):
            return None
        evidence = [row.summary for row in self.extra] + facts()
        if not evidence:
            return None
        payload = dict(spec.payload(), role=self.title[:100], facts=evidence)
        raw = self.ask(payload)
        if raw is None:
            return None
        # 代码只对应本题的选项顺序。模型不能直接选择 DOM 控件。
        codes = spec.codes()
        value = validate_reply(raw, list(codes), kind, evidence)
        if isinstance(value, list):
            if spec.max_choices is not None and len(value) > spec.max_choices:
                return None
            return [codes[code] for code in value]
        if kind in {"select", "radio"} and value is not None:
            return codes[value]
        return value
