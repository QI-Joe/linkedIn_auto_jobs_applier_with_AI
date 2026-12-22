"""跨平台的显式问答事实。地域及时间范围不明时不推断身份。"""
import json
from pathlib import Path
import re

from src.preparation.matching import read_mapping


def load_profile(directory: Path = Path("env")) -> dict:
    path = directory / "backup.yaml"
    profile = read_mapping(path) if path.is_file() else {}
    resume = directory / "plain_text_resume.yaml"
    if resume.is_file():
        details = read_mapping(resume)
        profile.setdefault("languages", details.get("languages", []))
        profile["country"] = details.get("personal_information", {}).get("country")
    jobsdb = directory / "panel_answers.json"
    if jobsdb.is_file():
        answers = json.loads(jobsdb.read_text(encoding="utf-8-sig"))
        fluent = answers.get("Which of the following languages are you fluent in?", [])
        if isinstance(fluent, list):
            profile["fluent"] = [item for item in fluent if isinstance(item, str)]
    return profile


def yes_no(value: object, options: list[str]) -> str | None:
    if type(value) is not bool:
        return None
    choices = {"yes", "是"} if value else {"no", "否"}
    matches = [o for o in options if o.strip().casefold() in choices]
    return matches[0] if len(matches) == 1 else None


def profile_answer(profile: dict, question: str, options: list[str], kind: str) -> str | list[str] | None:
    text = " ".join(question.casefold().split()).strip("* ?.")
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
    if kind in {"number", "text"}:
        match = re.fullmatch(r"how many years of (?:work )?experience do you have (?:with|in|as an?) (.+)", text)
        if match:
            role = re.sub(r"engineering$", "engineer", match[1]).replace(" ", "_")
            value = profile.get("DevelopRole", {}).get(role)
            years = re.fullmatch(r"(\d+) years?", str(value))
            if years:
                return years[1]
    if kind not in {"select", "radio"}:
        return None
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
