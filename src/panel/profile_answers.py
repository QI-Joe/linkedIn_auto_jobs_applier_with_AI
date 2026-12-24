"""跨平台的显式问答事实。地域及时间范围不明时不推断身份。"""
from collections.abc import Callable
from pathlib import Path
import re

from src.linkedin.field_spec import FieldSpec
from src.panel.jobsdb_choices import confirmed_years, duration_decision
from src.panel.answer_fallback import TENURE, supplement
from src.panel.answers import monthly_salary, supported_answer
from src.preparation.matching import read_mapping


def load_profile(directory: Path = Path("env")) -> dict:
    resume = directory / "plain_text_resume.yaml"
    if not resume.is_file():
        return {}
    profile = read_mapping(resume)
    for key in ("application_preferences", "confirmed_answers", "VisaInHK"):
        if not isinstance(profile.get(key, {}), dict):
            raise ValueError(f"{resume.name} 的 {key} 须为映射")
    profile["country"] = profile.get("personal_information", {}).get("country")
    fluent = profile.get("confirmed_answers", {}).get("Which of the following languages are you fluent in?", [])
    if isinstance(fluent, list):
        profile["fluent"] = [item for item in fluent if isinstance(item, str)]
    return profile


def postgraduate_enrolled(directory: Path = Path("env")) -> bool:
    """筛选时仅提供明确的在读标志，绝不发送整个 YAML。"""
    value = load_profile(directory).get("postgraduate_enrolled", False)
    if type(value) is not bool:
        raise ValueError("plain_text_resume.yaml 的 postgraduate_enrolled 须为布尔值")
    return value


def jobsdb_answers(questions: list[dict], directory: Path = Path("env"), *,
                   ask: Callable[[str, dict], str | None] | None = None, role: str = "",
                   report: Callable[[str, str], None] | None = None) -> dict[str, str | list[str]]:
    """工作台技术选择题由 Flash 判断。明确事实保持本地处理，CLI 无回调时沿用本地计算。"""
    profile = load_profile(directory)
    answers = {}
    confirmed = profile.get("confirmed_answers", {})
    for item in questions:
        label, kind, options = item["question"], item["type"], item["options"]
        source = "简历与确认资料"
        choices = kind in {"select", "radio", "checkbox"}
        duration = bool(TENURE.search(label))
        local = (not ask or not choices or not label
                 or (duration and (confirmed_years(profile, label) is not None
                                   or confirmed.get(label) == "No experience"))
                 or (not duration and (label in confirmed or profile_answer(profile, label, options, kind) is not None)))
        if local:
            answers.update(answers_from_profile([item], profile))
        if label and label not in answers and ask:
            if duration and kind in {"radio", "select"} and not local:
                result, source = duration_decision(profile, FieldSpec(label, kind, options), ask, role)
            elif duration and choices:
                result = None
                source = "已确认年限与选项不符或题型不支持"
            else:
                limit = str(item.get("maxlength", ""))
                result = supplement(profile, label, options, kind, ask, role=role,
                                    max_length=int(limit) if limit.isdigit() else None)
                source = "Flash · 已核验" if result is not None else "无可核实的选项或题目需本地确认"
            if result is not None:
                answers[label] = result
        if report:
            # 仅记录经校验的技术年限，方便事后辨认模型是否混淆了不同岗位。
            value = answers.get(label)
            if (TENURE.search(label) and re.search(r"experience|经[验历]|經[驗歷]", label, re.I)
                    and isinstance(value, str)
                    and re.fullmatch(r"(?:less than |more than )?\d{1,2}(?:[-–]\d{1,2}|\+)?(?: years?)?", value, re.I)):
                source += " · 年限 " + value
            report(label, source if label in answers else "未匹配 · " + source)
    return answers


def answers_from_profile(questions: list[dict], profile: dict) -> dict[str, str | list[str]]:
    """CLI 和工作台按同一个主 YAML 快照解析选择题。"""
    confirmed = profile.get("confirmed_answers", {})
    answers = {}
    for item in questions:
        question = item["question"]
        if not question:
            continue
        options, kind = item["options"], item["type"]
        duration = bool(re.search(r"\b(?:years?|months?)\b.*\bexperience\b|\bexperience\b.*\b(?:years?|months?)\b",
                                  question, re.I))
        value = None if duration else confirmed.get(question)
        if value is None and not duration:
            value = profile_answer(profile, question, options, kind)
            if value is None and kind in {"number", "text"}:
                value = monthly_salary(question, profile.get("application_preferences", {}))
        if value is None:
            mode = "number" if duration and kind == "text" else kind
            value = supported_answer(question, options, mode, profile=profile)
        if value is None and duration and confirmed.get(question) == "No experience":
            value = "No experience"
        values = value if isinstance(value, list) else [value]
        if not values or not all(isinstance(v, str) and v.strip() for v in values):
            continue
        if kind != "checkbox" and len(values) > 1:
            continue
        if kind in {"radio", "select", "checkbox"} and not all(v in options for v in values):
            continue
        answers[question] = value
    return answers


def yes_no(value: object, options: list[str]) -> str | None:
    if type(value) is not bool:
        return None
    choices = {"yes", "是"} if value else {"no", "否"}
    matches = [o for o in options if o.strip().casefold() in choices]
    return matches[0] if len(matches) == 1 else None


def profile_answer(profile: dict, question: str, options: list[str], kind: str) -> str | list[str] | None:
    text = " ".join(question.casefold().split()).strip("* ?.")
    if re.fullmatch(r"(?:what(?: is|['’]s) your notice period|how much notice are you required to give your current employer"
                    r"|how soon can you start(?: work)?)", text):
        notice = profile.get("availability", {}).get("notice_period")
        if isinstance(notice, str) and kind == "text":
            return notice
        if isinstance(notice, str) and kind in {"select", "radio"}:
            labels = {notice.casefold()}
            if notice.casefold() == "within two weeks":
                labels.update({"within 2 weeks", "two weeks", "2 weeks"})
            return next((opt for opt in options if opt.casefold() in labels), None)
    languages = {x["language"].casefold(): x["proficiency"].casefold()
                 for x in profile.get("languages", []) if x.get("language") and x.get("proficiency")}
    if kind == "checkbox" and re.fullmatch(
            r"what languages? can you speak at a native or business level|"
            r"what language\(s\) can you speak at a native or business level", text):
        fluent = {name.casefold() for name in profile.get("fluent", [])}
        fluent.update(name for name, level in languages.items()
                      if level in {"native", "professional", "business", "fluent", "native or bilingual"})
        if "mandarin" in fluent and not any(o.casefold() == "mandarin" for o in options):
            fluent.add("chinese")
        return [o for o in options if o.casefold() in fluent] or None
    if kind in {"number", "text"} and "experience_details" not in profile:
        match = re.fullmatch(r"how many years of (?:work )?experience do you have (?:with|in|as an?) (.+)", text)
        if match:
            role = re.sub(r"engineering$", "engineer", match[1]).replace(" ", "_")
            value = profile.get("DevelopRole", {}).get(role)
            years = re.fullmatch(r"(\d+) years?", str(value))
            if years:
                return years[1]
    if kind not in {"select", "radio"}:
        return None
    if re.fullmatch(r"are you (?:currently )?(?:a postgraduate student|enrolled in a postgraduate program(?:me)?)", text):
        return yes_no(profile.get("postgraduate_enrolled"), options)
    visa = profile.get("VisaInHK", {})
    hk = str(profile.get("country", "")).casefold() in {"hong kong", "hong kong sar"}
    if text == "where do you currently live" and hk and kind == "select":
        return next((o for o in options if o.casefold() in {"hong kong", "hong kong sar"}), None)
    if hk and text == ("will you require employer sponsorship for a work visa or work permit in the "
                       "country where you currently reside or are currently based"):
        return yes_no(visa.get("future_sponsorship"), options)
    if re.fullmatch(r"are you (?:legally )?(?:authori[sz]ed|eligible|permitted) to work in hong kong(?: sar)?"
                    r"|do you have (?:the )?right to work in hong kong(?: sar)?", text):
        return yes_no(visa.get("authorized_now"), options)
    if re.fullmatch(
            r"will you (?:now or in the future )?(?:require|need) (?:employer )?"
            r"(?:(?:work |employment )?visa sponsorship|sponsorship(?: for (?:employment visa status|"
            r"a work visa(?: or work permit)?))?)(?: in (?:the future|hong kong(?: sar)?))?", text):
        return yes_no(visa.get("future_sponsorship"), options)
    level = re.fullmatch(r"what is your level of proficiency in ([a-z ]+)", text)
    fluent = re.fullmatch(r"are you fluent in ([a-z]+)(?:\?? \(native / professional level\))?", text)
    if level or fluent:
        name = (level or fluent)[1]
        # LinkedIn 的泛中文下拉题，不能据此推断粤语。
        ability = languages.get(name) or (languages.get("mandarin") if name == "chinese" and level else None)
        if not ability:
            return None
        if fluent:
            if ability in {"fundamental", "beginner", "basic", "intermediate"}:
                return yes_no(False, options)
            if ability in {"fluent", "native", "professional", "native or bilingual"}:
                return yes_no(True, options)
            return None
        choices = {o.casefold(): o for o in options}
        if ability in choices:
            return choices[ability]
        return choices.get({"native": "native or bilingual", "intermediate": "conversational"}.get(ability, ""))
    return None
