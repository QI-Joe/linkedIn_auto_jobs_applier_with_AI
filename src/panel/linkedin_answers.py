"""LinkedIn 专用答题器。敏感事实只读本地确认表，技术题可用面板选择的模型。"""
from collections.abc import Callable
from datetime import date
import json
from pathlib import Path
import re

from src.linkedin.questions import cover_letter_field, plain_text
from src.linkedin.field_spec import FieldResolver, FieldSpec, normalize_prompt
from src.panel.answers import monthly_salary, supported_answer
from src.panel.answer_fallback import supplement
from src.panel.experience import (Request, build_records, corroborated, duration_answer, eligible,
                                  experience_request, select_months)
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

def facts(path: Path = Path("env/plain_text_resume.yaml")) -> list[str]:
    """技术题保留角色、具体成果和项目，不能把不相干项目拼成一份工作。"""
    try:
        profile = read_mapping(path)
    except FileNotFoundError:
        return []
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
                 path: Path = Path("env/plain_text_resume.yaml"), *,
                 audit: Callable[[FieldSpec, str], None] | None = None,
                 letter: Callable[[], str] | None = None, location: str = "") -> None:
        self.location = location
        self.audit = audit
        self.letter = letter
        self.title = title
        self.model = model
        self.report = report
        self.client = None
        self.path = path if path.name == "plain_text_resume.yaml" else path / "plain_text_resume.yaml"
        self.profile = load_profile(self.path.parent)
        self.preferences = self.profile.get("application_preferences", {})
        self.records = build_records(self.profile, date.today())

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
            salary = re.fullmatch(r"what(?: is|'s) your (current|expected) salary(?:\? is it negotiable)?", text)
            if salary and re.search(r"\bhong kong\b|香港", self.location, re.I):
                amount = monthly_salary(salary[1] + " monthly salary", self.preferences)
                # 香港本地招聘表的金额题仅接受数字，沿用申请偏好的 HKD 月薪，不承诺议价。
                return amount
            name = preferred_name(question, self.preferences)
            if name:
                return name
            if re.fullmatch(r"(?:what is (?:the name of )?your )?current (?:employer(?:/company)?|company)(?: name)?", text):
                employers = [item.get("company") for item in self.profile.get("experience_details", [])
                             if re.search(r"[-–]\s*(?:now|present|current)$", item.get("employment_period") or "", re.I)]
                if len(employers) == 1 and employers[0]:
                    return employers[0]
                return self.preferences.get("current_employer")
            if text == "enter city or location":
                info = self.profile.get("personal_information", {})
                if info.get("country", "").casefold() in ("hong kong", "hong kong sar") and info.get("city"):
                    return f"{info['city']}, Hong Kong SAR"
        if kind == "select" and text.startswith("how did you hear about our job opening?"):
            # 来源为当前 LinkedIn 站内申请。无 LinkedIn 选项时使用明确的其他社交媒体。
            for label in ("linkedin", "other social media : twitter/facebook /telegram etc", "other"):
                match = next((o for o in options if o.strip().casefold() == label), None)
                if match:
                    return match
        if kind not in {"select", "radio"}:
            return None
        if text in {"您是否愿意到此工作地点上班", "您是否願意到此工作地點上班",
                    "are you comfortable commuting to this job's location",
                    "are you comfortable working in an onsite setting"}:
            # 现场办公许可只适用于实际位于香港的职位。
            if not re.search(r"\bhong kong\b|香港", self.location, re.I):
                return None
            from src.panel.profile_answers import yes_no
            return yes_no(self.preferences.get("hong_kong_onsite"), options)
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

    def ask(self, payload: dict, system: str | None = None) -> str | None:
        from src.panel.models import Screen
        instruction = system or SKILL.read_text(encoding="utf8").split("---", 2)[-1]
        if self.model == "harness":
            from src.harness.router import Router
            result = Router(retries=1).ask("employer_answer", instruction, payload, tokens=640)
            return json.dumps(result, ensure_ascii=False)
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
        name = question.strip(" *:：.").casefold()
        if kind in {"textarea", "text", "url"} and name in {"add your portfolio link", "portfolio link"}:
            # 作品集只用 YAML 已提供的个人链接，不能让模型编造 URL。
            info = self.profile.get("personal_information", {})
            url = info.get("portfolio") or info.get("github")
            return url if isinstance(url, str) and re.fullmatch(r"https://[^\s/]+/[^\s]+", url) else None
        if kind == "textarea" and name in {"summary", "professional summary"}:
            return supplement(self.profile, "Summarize your professional experience relevant to this role.",
                              [], kind, lambda system, data: self.ask(data, system), role=self.title,
                              max_length=spec.max_length, required=spec.required)
        if cover_letter_field(question, kind):
            if self.letter is None:
                return None
            text = self.letter()
            return text if isinstance(text, str) and plain_text(text.replace("\n", " ")) else None
        if re.search(r"cover(?:ing)? letter|求[职職]信", question, re.I):
            return None
        confirmed = self.confirmed_field(question, options, kind)
        if confirmed is not None:
            return confirmed
        if re.fullmatch(r"您(?:目前)?有多少年工程[师師]工作[经經][验驗][?？]?", question):
            return supported_answer("How many years of engineering experience do you have?", options,
                                    "number" if kind == "text" else kind, profile=self.profile)
        request = experience_request(question)
        if request:
            mode = "number" if kind == "text" else kind
            local = supported_answer(question, options, mode, profile=self.profile)
            if local is not None:
                return local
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
        local = None if request else supported_answer(question, options, mode, profile=self.profile)
        if local is not None:
            return local
        if self.records and kind != "url" and spec.format != "digits_only":
            return supplement(self.profile, question, options, kind, lambda system, data: self.ask(data, system),
                              role=self.title, max_length=spec.max_length, max_choices=spec.max_choices,
                              required=spec.required)
        if (mode in {"number", "url"} or spec.format == "digits_only" or LOCAL_ONLY.search(question)
                or len(question) > 500
                or len(options) > 40 or any(len(o) > 160 for o in options)
                or PRIVATE.search(" ".join([question, *options]))):
            return None
        evidence = facts(self.path)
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
