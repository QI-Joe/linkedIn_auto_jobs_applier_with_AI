"""年限控件的格式与单位。只校验模型给出的答案，不从履历生成候选值。"""
from dataclasses import dataclass
import re
from unicodedata import normalize

from src.linkedin.field_spec import FieldSpec


LIMITS = {"related": (12, 24), "close": (24, 48)}
MONTH = re.compile(r"\b(?:months?|mos?)\b|[个個]?月", re.I)
NUMBER = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,3})?")
# 只解析控件中明示的数字与单位，不用岗位词表决定答案。
LABEL = re.compile(r"(\d{1,4})(?:\s*(?:years?|yrs?|months?|mos?|年|[个個]?月))?", re.I)
MINIMUM = re.compile(r"(\d+)\s*(?:\+\s*(?:years?|months?|年|[个個]?月)?|(?:years?|months?|年|[个個]?月)\s*(?:\+|or more|以上))", re.I)
BAND = re.compile(r"(\d+)\s*(?:years?|months?|年|[个個]?月)?\s*(?:-|–|—|to|至|到)\s*(\d+)\s*(?:years?|months?|年|[个個]?月)?", re.I)


@dataclass(frozen=True)
class Choice:
    value: str
    months: float


def _scale(label: str, question: str) -> int:
    if MONTH.search(label):
        return 1
    if re.search(r"\by(?:ears?|rs?)\b|年", label, re.I):
        return 12
    return 1 if MONTH.search(question) else 12


def numeric_valid(spec: FieldSpec, value: str) -> bool:
    return bool(NUMBER.fullmatch(value)) and spec.accepts_text(value)


def validated_choice(spec: FieldSpec, reply: dict, scope: str) -> Choice | None:
    answer = reply.get("answer")
    if type(answer) not in (str, int, float) or reply.get("reasonable") is False:
        return None
    value = str(answer).strip()
    if not value:
        return None
    if not spec.options:
        if not numeric_valid(spec, value):
            return None
        months = float(value) * _scale("", spec.title)
    else:
        value = spec.codes().get(value, value)
        if value not in spec.options:
            return None
        label = normalize("NFKC", value).strip()
        unit = _scale(label, spec.title)
        exact = LABEL.fullmatch(label)
        band = BAND.fullmatch(label)
        if label.casefold() in {"no experience", "无经验", "無經驗"}:
            months = 0
        elif exact:
            months = int(exact[1]) * unit
        else:
            months = reply.get("months")
            if type(months) is not int or months < 0:
                return None
            if band and not int(band[1]) <= months // unit <= int(band[2]):
                return None
            minimum = MINIMUM.fullmatch(label)
            if minimum and months < int(minimum[1]) * unit:
                return None
    if scope in LIMITS:
        low, high = LIMITS[scope]
        if not low <= months <= high:
            return None
    return Choice(value, months)


def one_year(spec: FieldSpec) -> str | None:
    """仅在模型认定为可估算的职业题后，映射一年，不猜选项顺序。"""
    if not spec.options:
        value = "12" if _scale("", spec.title) == 1 else "1"
        return value if numeric_valid(spec, value) else None
    bands = []
    for option in spec.options:
        label = normalize("NFKC", option).strip()
        unit = _scale(label, spec.title)
        exact = LABEL.fullmatch(label)
        if exact and int(exact[1]) * unit == 12:
            return option
        band = BAND.fullmatch(label)
        if band and int(band[1]) * unit <= 12 <= int(band[2]) * unit:
            bands.append(option)
        minimum = MINIMUM.fullmatch(label)
        if minimum and int(minimum[1]) * unit == 12:
            bands.append(option)
    return bands[0] if len(bands) == 1 else None
