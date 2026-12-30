"""LinkedIn 专用答题器。敏感事实只读本地确认表，技术题可用面板选择的模型。"""
from collections.abc import Callable
from dataclasses import replace
from datetime import date
import json
from pathlib import Path
import re

from src.linkedin.questions import cover_letter_field, plain_text
from src.linkedin.field_spec import FieldResolver, FieldSpec, PROFILE_LINK, normalize_prompt, duration_field, TENURE
from src.panel.answers import monthly_salary
from src.panel.answer_trace import Trace
from src.panel.answer_fallback import supplement
from src.panel.experience_review import decide
from src.panel.field_intent import resolve_intent
from src.panel.semantic_answers import SYSTEM, semantic_answer
from src.panel.experience import build_records
from src.panel.profile_answers import load_profile, profile_answer, yes_no
from src.preparation.matching import read_mapping

SKILL = Path(__file__).resolve().parents[2] / "skills/linkedin-answers/SKILL.md"
NOTICE = re.compile(r"(?:(?:what(?: is|['’]s)|how long is) your )?notice period"
                    r"(?:\s*\(?(?:in )?(days?|weeks?|months?)\)?)?", re.I)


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


class LinkedInAnswers(FieldResolver):
    def __init__(self, title: str, model: str, report: Callable[[str], None],
                 path: Path = Path("env/plain_text_resume.yaml"), *,
                 audit: Callable[[FieldSpec, str], None] | None = None,
                 letter: Callable[[], str] | None = None, location: str = "", description: str = "",
                 trace: Trace | None = None) -> None:
        self.location = location
        self.description = description
        self.audit = audit
        self.letter = letter
        self.title = title
        self.model = model
        self.report = report
        self.client = None
        self.generated_text: dict[str, str] = {}
        self.path = path if path.name == "plain_text_resume.yaml" else path / "plain_text_resume.yaml"
        self.profile = load_profile(self.path.parent)
        self.preferences = self.profile.get("application_preferences", {})
        self.trace = trace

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

    def notice(self, question: str, numeric: bool) -> str | None:
        # 只有明确的通知期题才允许按数字换算，不能把到岗日期当成时长。
        title = re.sub(r"[?.,:\s]*(?:please (?:put|enter) )?(?:numbers?|digits?) only[. ]*$",
                       "", question, flags=re.I).strip(" *?.:")
        match = NOTICE.fullmatch(title)
        if not match:
            return None
        availability = self.profile.get("availability", {})
        value = availability.get("notice_period")
        if not isinstance(value, str):
            return None
        if not numeric and not match[1]:
            return value
        # 已确认无单位且只收数字时默认按天。明确的周、月单位优先。
        unit = match[1] or availability.get("numeric_notice_unit", "days")
        if not isinstance(unit, str):
            return None
        unit = unit.lower().rstrip("s") + "s"
        result = profile_answer(self.profile, f"What is your notice period (in {unit})?", [], "number")
        return result if isinstance(result, str) else None

    def repair_field(self, spec: FieldSpec, previous: str) -> str | None:
        """拒绝后先做等义格式修正。仅原先由模型撰写的技术文本可交回模型缩写。"""
        question = normalize_prompt(spec.title)
        if spec.kind not in {"number", "text", "textarea"}:
            return None
        value = self.notice(question, numeric=True)
        if value and self.notice(question, numeric=False) == previous:
            return value
        if "notice" in question.casefold() and previous == self.profile.get("availability", {}).get("notice_period"):
            return resolve_intent(replace(spec, numeric=True), self.profile,
                                  lambda system, data: self.ask(data, system))
        if self.generated_text.get(spec.title) != previous or spec.format != "text":
            return None
        # 不把站点原文、之前的输入值或错误消息拼入指令，重新核验证据。
        result = semantic_answer(self.profile, question, [], spec.kind,
                                 lambda data: self.ask(data, SYSTEM), role=self.title, rejected_answer=previous,
                                 max_length=spec.max_length, required=spec.required, description=self.description, trace=self.trace)
        return result if isinstance(result, str) else None

    def confirmed_field(self, question: str, options: list[str], kind: str) -> str | None:
        """跨岗位复用用户明确提供的事实。限定题型、完整题干和选项，不套用相近技术。"""
        text = question.casefold().replace("’", "'").strip("* ?.")
        if kind in {"text", "number", "textarea"} and re.fullmatch(
                r"(?:what(?: is|'s) your )?expected annual salary (?:\(hkd\)|in hkd|hkd)"
                r"(?:\? (?:please )?(?:put |enter )?(?:numbers?|digits?) only)?", text):
            # 仅按明确的预期月薪年化，不推断最低年收入、奖金或现有总薪酬。
            amount = monthly_salary("expected monthly salary", self.preferences)
            return str(int(amount) * 12) if amount else None
        if kind == "text":
            if text in {"where are you currently based? (city)", "current city", "city of residence"}:
                city = self.profile.get("personal_information", {}).get("city")
                return city if isinstance(city, str) and city.strip() else None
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
            if text in {"enter city or location", "what is your current location", "current location"}:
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
        if text == "do you require a visa sponsorship to work in hong kong":
            # 只处理当前已持 IANG 且可工作的香港题。未来续签仍使用 future_sponsorship。
            visa = self.profile.get("VisaInHK", {})
            if visa.get("authorized_now") is True and visa.get("visa_type") == "IANG":
                return yes_no(False, options)
        if text in {"您是否愿意到此工作地点上班", "您是否願意到此工作地點上班",
                    "are you comfortable commuting to this job's location",
                    "are you comfortable working in an onsite setting"}:
            # 现场办公许可只适用于实际位于香港的职位。
            if not re.search(r"\bhong kong\b|香港", self.location, re.I):
                return None
            return yes_no(self.preferences.get("hong_kong_onsite"), options)
        employer = re.fullmatch(r"have you ever been employed (?:at|by) (.+?)(?: before)?", text)
        if employer:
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
                    return yes_no(True, options)
        return None

    def ask(self, payload: dict, system: str | None = None) -> str | None:
        from src.panel.models import Screen
        instruction = system or SKILL.read_text(encoding="utf8").split("---", 2)[-1]
        if self.model == "harness":
            from src.harness.router import Router
            result = Router().ask("employer_answer", instruction, payload, tokens=640)
            return json.dumps(result, ensure_ascii=False)
        try:
            if self.client is None:
                self.client = Screen(self.model).client.llm
            reply = self.client.invoke([("system", instruction), ("human", json.dumps(payload, ensure_ascii=False))])
        except Exception as exc:
            self.report(f"答题模型调用失败（{type(exc).__name__}），未代填")
            return None
        return reply.content if isinstance(reply.content, str) else None

    def resolve(self, question: str, options: list[str], kind: str, spec: FieldSpec) -> str | list[str] | None:
        name = question.strip(" *:：.").casefold()
        if re.search(r"\b(?:convict\w*|crime|criminal|sanctions?|relatives?|family members?)\b", question, re.I):
            value = self.profile.get("confirmed_answers", {}).get(spec.title)
            return value if kind in {"select", "radio"} and value in options else None
        if kind in {"text", "textarea", "number"}:
            notice = self.notice(question, numeric=spec.format == "number")
            if notice is not None:
                return notice
        if kind in {"textarea", "text", "url"} and PROFILE_LINK.fullmatch(name):
            url = self.profile.get("personal_information", {}).get("linkedin")
            if isinstance(url, str) and re.fullmatch(r"https://(?:www\.)?linkedin\.com/in/[\w%.-]+/?", url, re.I):
                return url
            return None
        if spec.format == "monthly_hkd":
            amount = monthly_salary("expected monthly salary", self.preferences)
            return f"HKD {amount} per month" if amount else None
        if kind in {"textarea", "text", "url"} and name in {"add your portfolio link", "portfolio link"}:
            # 作品集只用 YAML 已提供的个人链接，不能让模型编造 URL。
            info = self.profile.get("personal_information", {})
            url = info.get("portfolio") or info.get("github")
            return url if isinstance(url, str) and re.fullmatch(r"https://[^\s/]+/[^\s]+", url) else None
        if kind == "textarea" and name in {"summary", "professional summary"}:
            return supplement(self.profile, "Summarize your professional experience relevant to this role.",
                              [], kind, lambda system, data: self.ask(data, system), role=self.title,
                              max_length=spec.max_length, required=spec.required, description=self.description, trace=self.trace)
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
        if duration_field(question):
            result, trace = decide(self.profile, replace(spec, title=question),
                                   lambda system, data: self.ask(data, system), self.title, self.description, audit=self.trace)
            self.report(f"年限核对 · {trace}" + (f" · 年限 {result}" if result else " · 未匹配"))
            return result
        known = self.profile.get("confirmed_answers", {}).get(spec.title)
        if kind in {"select", "radio"} and isinstance(known, str) and known in options:
            return known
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
        value = resolve_intent(spec, self.profile, lambda system, data: self.ask(data, system))
        if value is not None:
            return value
        if re.fullmatch(r"are you currently employed\??", question, re.I):
            employed = self.preferences.get("employed")
            if type(employed) is bool:
                answer = "yes" if employed else "no"
                return next((o for o in options if o.casefold() == answer), None)
        if kind != "url" and spec.format != "digits_only":
            result = supplement(self.profile, question, options, kind, lambda system, data: self.ask(data, system),
                                role=self.title, description=self.description, max_length=spec.max_length, max_choices=spec.max_choices,
                                required=spec.required, trace=self.trace)
            if spec.format == "text" and isinstance(result, str) and not TENURE.search(question):
                self.generated_text[spec.title] = result
            return result
        return None
