"""无浏览器依赖的题目描述。绝不携带预填值、简历或联系人。"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
import re
from string import ascii_uppercase

MONEY = re.compile(r"salary|remuneration|compensation|monthly pay|amount|hkd|薪|工资|工資|金额|金額", re.I)
LIMIT = re.compile(r"(?:up to|at most|max(?:imum)?(?: of)?|最多选?择?|最多選擇)\s*(\d+)", re.I)
OPTIONAL = re.compile(r"(?:[\s(（\[]|^)(optional|选填|選填|非必填|可选|可選)[\])）\s:]*$", re.I)
PROFILE_LINK = re.compile(r"linkedin(?: profile)?(?: (?:url|link))?", re.I)
# 只识别年限字段及其单位，岗位相关性由答题模型判断。
TENURE = re.compile(r"\b(?:years?|months?|yrs?|mos?|how long|tenure)\b|多少年|几年|幾年|年资|年資|年限|(?:多少|几|幾|[0-9]+)[个個]?月|[0-9]+年", re.I)


def duration_field(question: str) -> bool:
    return bool(TENURE.search(question) and re.search(
        r"\b(?:experience|worked|working|using|tenure|(?:years?|months?|how long) (?:as|have you been (?:a|an)))\b"
        r"|经[验历]|經[驗歷]|年資|年资|年限|工作了", question, re.I))

MONTH_OR_YEAR = re.compile(r"what is your expected compensation \(month/annual\) in Hong Kong Dollars\??", re.I)


@dataclass(frozen=True)
class FieldSpec:
    title: str
    kind: str
    options: list[str]
    required: bool | None = None
    max_length: int | None = None
    max_choices: int | None = None
    minimum: str | None = None
    maximum: str | None = None
    numeric: bool = False

    @property
    def format(self) -> str:
        if self.kind in {"radio", "select"}:
            return "one_code"
        if self.kind == "checkbox":
            return "code_list"
        # 只有明确允许任选月薪或年薪的多行框才附带单位，避免裸金额被理解成年薪。
        if self.kind == "textarea" and MONTH_OR_YEAR.fullmatch(self.title.strip()):
            return "monthly_hkd"
        if MONEY.search(self.title):
            return "digits_only"
        if self.numeric or self.kind == "number" or duration_field(self.title) or re.search(
                r"how many years|^years\??$|多少年|(?:numbers?|digits?) only|只(?:能)?填数字", self.title, re.I):
            return "number"
        return "text"

    def accepts_text(self, value: str) -> bool:
        if self.max_length is not None and len(value.encode("utf-16-le")) // 2 > self.max_length:
            return False
        if self.format == "monthly_hkd":
            return bool(re.fullmatch(r"HKD [0-9]+ per month", value))
        if self.format in {"digits_only", "number"}:
            pattern = r"[0-9]+" if self.format == "digits_only" else r"[0-9]+(?:\.[0-9]+)?"
            if not re.fullmatch(pattern, value):
                return False
            if self.minimum and float(value) < float(self.minimum):
                return False
            if self.maximum and float(value) > float(self.maximum):
                return False
        return True

    def codes(self) -> dict[str, str]:
        # 选项仅在当前问题内编号，页面重排不会改变历史答案的含义。
        alphabet = ascii_uppercase + "abcdefghijklmnopqrstuvwxyz"
        return dict(zip(alphabet, self.options))

    def payload(self) -> dict:
        return dict(question=self.title, kind=self.kind, required=self.required, format=self.format,
                    options=self.codes(), max_length=self.max_length, max_choices=self.max_choices,
                    minimum=self.minimum, maximum=self.maximum)


class FieldResolver(ABC):
    @abstractmethod
    def answer_field(self, spec: FieldSpec) -> str | list[str] | None:
        """答题器只接收题目描述，没有 DOM 或工具权限。"""

    def record(self, spec: FieldSpec, outcome: str) -> None:
        """工作台按需记录题目，不记录填写内容。"""

    def repair_field(self, spec: FieldSpec, previous: str) -> str | None:
        """仅处理已定位到本题的校验错误，默认不猜测替代值。"""
        return None


def normalize_prompt(text: str) -> str:
    text = OPTIONAL.sub("", text).strip()
    degree = re.fullmatch(r"[你您]是否已(?:获得|獲得)(学士|學士|硕士|碩士)(?:学位|學位)(?:学历|學歷)?[？?]?", text)
    if degree:
        level = "Bachelor" if degree[1] in {"学士", "學士"} else "Master"
        return f"Have you completed the following level of education: {level}'s Degree?"
    language = re.fullmatch(r"[你您]的(英语|英語|英文|中文|日语|日語|日文|粤语|粵語)水平如何[？?]?", text)
    if language:
        lang = {"英": "English", "中": "Chinese", "日": "Japanese", "粤": "Cantonese", "粵": "Cantonese"}
        return f"What is your level of proficiency in {lang[language[1][0]]}?"
    for pattern, replacement in (
        (r"香港(?:特別行政區|特别行政区)?", "Hong Kong"),
        (r"(?<=in )中文(?=\s*[?？]?$)", "Chinese"),
        (r"(?<=in )英[文语語](?=\s*[?？]?$)", "English"),
    ):
        text = re.sub(pattern, replacement, text, flags=re.I)
    return text.replace("？", "?").strip()
