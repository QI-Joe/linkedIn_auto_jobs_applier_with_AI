"""仅按岗位专属的确认表填写标准控件，未知问题交给人工。"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
import json
import unicodedata
from pathlib import Path

from selenium.common.exceptions import ElementNotInteractableException, ElementClickInterceptedException, NoSuchElementException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import Select
from src.utils.interaction import before_action
from src.linkedin.field_spec import FieldResolver, FieldSpec, LIMIT, OPTIONAL


def plain_text(value: str) -> bool:
    # WebDriver 会把私用区字符解释成 Enter 等特殊按键。
    return bool(value.strip()) and value.isprintable() and all(unicodedata.category(c) != "Co" for c in value)


Answer = str | list[str]


class ConfirmedAnswers(dict[str, Answer]):
    """只查本岗位由用户确认的答案，不将站点预填和模型生成结果升级为用户确认。"""
    def __init__(self, values: dict, metadata: dict, path: Path) -> None:
        super().__init__(values)
        self.metadata = metadata
        self.modified = path.stat().st_mtime
        dependencies = [path.parent / "preferences.json", path.parent.parent / "backup.yaml",
                        path.parent.parent / "plain_text_resume.yaml", path.parent.parent / "panel_answers.json"]
        self.updated = max((p.stat().st_mtime for p in dependencies if p.exists()), default=0)

    def lookup(self, title: str, kind: str, options: list[str]) -> Answer | None:
        value = self.get(title)
        if value is None:
            return None
        entry = self.metadata.get(title)
        if entry is None:
            # 无版本的历史答案不可覆盖后来的个人设置，也不能凭文本猜多选或时效敏感事实。
            if isinstance(value, list) or re.search(
                    r"salary|current|visa|sponsor|authori[sz]|permit|eligib|years?|months?|employ|"
                    r"language|fluent|proficiency|薪|签证|簽證|年资|年資|目前|语言|語言", title, re.I):
                return None
            stamp = datetime.fromtimestamp(self.modified, timezone.utc)
        else:
            if not isinstance(entry, dict) or entry.get("source") != "user" or entry.get("kind") != kind:
                return None
            originals = entry.get("options", [])
            if not isinstance(originals, list) or not all(isinstance(o, str) for o in originals):
                return None
            if sorted(originals) != sorted(options):
                return None
            try:
                stamp = datetime.fromisoformat(entry["confirmed_at"])
            except (KeyError, TypeError, ValueError):
                return None
        if stamp.tzinfo is None or stamp.timestamp() < self.updated:
            return None
        age = datetime.now(timezone.utc) - stamp
        return value if timedelta() <= age <= timedelta(days=30) else None


def load_answers(path: Path | None, job_id: str) -> dict[str, Answer]:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("platform") != "linkedin" or data.get("job_id") != job_id:
        raise ValueError("确认表的平台或职位 ID 不一致")
    answers = data.get("answers")
    metadata = data.get("metadata", {})
    if not isinstance(answers, dict) or not isinstance(metadata, dict):
        raise ValueError("确认表答案或版本信息无效")
    for title, value in answers.items():
        items = value if isinstance(value, list) else [value]
        if not title.strip() or not items or not all(isinstance(i, str) and plain_text(i) for i in items):
            raise ValueError("请以准确题干和非空单行文字提供已确认答案")
    return ConfirmedAnswers(answers, metadata, path)


def label_for(container: WebElement, field: WebElement) -> WebElement | None:
    key = field.get_attribute("id")
    labels = [el for el in container.find_elements(By.TAG_NAME, "label")
              if key and el.get_attribute("for") == key and el.is_displayed()]
    if not labels:
        # 支持 label 包裹 input，限制到同一分组的一个可见标签。
        labels = [el for el in container.find_elements(By.TAG_NAME, "label")
                  if not el.get_attribute("for") and el.is_displayed()
                  and el.find_elements(By.CSS_SELECTOR, "input,select,textarea") == [field]]
    return labels[0] if len(labels) == 1 else None


def field_prompt(dialog: WebElement, field: WebElement) -> str:
    # 新版表单也使用 aria-labelledby 指向同一弹窗中的题干。
    references = (field.get_attribute("aria-labelledby") or "").split()
    if references:
        nodes = dialog.find_elements(By.CSS_SELECTOR, "[id]")
        parts = []
        for key in references:
            found = [node for node in nodes if node.get_attribute("id") == key]
            if len(found) != 1 or not found[0].is_displayed() or not found[0].text.strip():
                return ""
            parts.append(found[0].text.strip())
        return " ".join(parts)
    label = label_for(dialog, field)
    if label:
        return label.text.strip().rstrip("*").strip()
    return (field.get_attribute("aria-label") or field.accessible_name or "").strip().rstrip("*").strip()


def question_titles(dialog: WebElement) -> list[str]:
    """只回报显式题干，不使用输入值、选中项或整个弹窗正文。"""
    titles = []
    for node in dialog.find_elements(By.CSS_SELECTOR, 'legend,label[for],input[aria-label],textarea[aria-label],select[aria-label]'):
        if not node.is_displayed():
            continue
        if node.tag_name == "label":
            target = node.get_attribute("for")
            controls = dialog.find_elements(By.CSS_SELECTOR, 'input[type=radio],input[type=checkbox]')
            if any(el.get_attribute("id") == target for el in controls):
                continue
        text = node.text if node.tag_name in {"label", "legend"} else node.get_attribute("aria-label")
        title = " ".join((text or "").split()).rstrip("*")[:120]
        if title and title not in titles and "@" not in title:
            titles.append(title)
    return titles[:8]


Resolver = Callable[[str, list[str], str], str | list[str] | None] | FieldResolver

# 读取同一个题组的标签及必填标志，不读取输入值，也不把其他题的星号套到本题。
REQUIRED_STATE = """
const f=arguments[0], dialog=arguments[1];
const group=f.matches('input[type=radio],input[type=checkbox]') ?
    f.closest('fieldset,[role=group],[role=radiogroup]') : null;
const fields=group ? [group,...group.querySelectorAll('input')] : [f];
const labels=group ? [group.querySelector('legend'),group.querySelector(':scope > p'),
    group.previousElementSibling?.matches('p') ? group.previousElementSibling : null] : [...(f.labels || [])];
for (const field of fields) {
    for (const id of (field.getAttribute('aria-labelledby') || '').split(' ')) {
        if(id) labels.push(document.getElementById(id));
    }
}
const prompts=labels.filter(n=>n && dialog.contains(n)).map(n=>n.innerText || '');
for (const field of fields) prompts.push(field.getAttribute('aria-label') || '');
if(fields.some(n=>n.required || n.getAttribute('aria-required')==='true') ||
   prompts.some(s=>/[*＊]|[(（]required[)）]|必填/i.test(s.replaceAll('非必填','')))) return true;
if(fields.some(n=>n.getAttribute('aria-required')==='false') ||
   prompts.some(s=>/optional|选填|選填|非必填|可選|可选/i.test(s))) return false;
if(dialog.querySelector('input[required],select[required],textarea[required],[aria-required=true]') ||
   Array.from(dialog.querySelectorAll('label,legend,p')).some(n=>/[*＊]$/.test(n.innerText.trim()))) return false;
return null;
"""


@dataclass
class Question:
    title: str
    kind: str
    field: WebElement
    options: list[str]
    controls: list[tuple[WebElement, WebElement]]

    def describe(self, dialog: WebElement) -> FieldSpec:
        required = self.field.parent.execute_script(REQUIRED_STATE, self.field, dialog)
        if type(required) is not bool:
            required = False if OPTIONAL.search(self.title) else None
        length = self.field.get_attribute("maxlength")
        limit = LIMIT.search(self.title) if self.kind == "checkbox" else None
        def bound(key: str) -> str | None:
            value = self.field.get_attribute(key)
            return value if isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", value) else None

        return FieldSpec(self.title, self.kind, self.options, required,
                         int(length) if isinstance(length, str) and length.isdigit() else None,
                         int(limit[1]) if limit else None, bound("min"), bound("max"))

    def blank(self) -> bool:
        if self.kind == "select":
            return not self.field.get_attribute("value") or not self.valid(self.current())
        return not self.current()

    def current(self) -> Answer:
        if self.kind in {"radio", "checkbox"}:
            selected = [name for name, (control, _) in zip(self.options, self.controls) if control.is_selected()]
            return selected if self.kind == "checkbox" else (selected[0] if len(selected) == 1 else "")
        if self.kind == "select":
            return Select(self.field).first_selected_option.text.strip()
        return self.field.get_attribute("value") or ""

    def matches(self, expected: Answer) -> bool:
        """只读核验，不能重写被站点改回的答案或再次调用答题模型。"""
        try:
            current = self.current()
        except NoSuchElementException:
            return False
        if self.kind == "checkbox":
            return isinstance(expected, list) and set(current) == set(expected)
        return current == expected

    def valid(self, answer: Answer | None) -> bool:
        if self.kind == "checkbox":
            if not isinstance(answer, list) or not answer or not all(isinstance(x, str) for x in answer):
                return False
            if "programming language" in self.title.casefold():
                names = {re.sub(r" (beginner|intermediate|advanced|expert)$", "", a.casefold()) for a in answer}
                if len(names) != len(answer):
                    return False
            if len(set(answer)) != len(answer) or not set(answer).issubset(self.options):
                return False
            limit = re.search(r"(?:up to|at most|max(?:imum)?(?: of)?|最多选?择?)\s*(\d+)", self.title, re.I)
            return not limit or len(answer) <= int(limit[1])
        if not isinstance(answer, str) or not plain_text(answer):
            return False
        if self.kind in {"select", "radio"}:
            return self.options.count(answer) == 1 and not re.fullmatch(
                r"select (?:an? )?option|please select|请选择|請選擇", answer, re.I)
        if self.kind == "number" or re.search(r"monthly salary|how many years|^years\??$|月薪|多少年", self.title, re.I):
            if not re.fullmatch(r"\d+(?:\.\d+)?", answer):
                return False
        limit = self.field.get_attribute("maxlength")
        return not limit or not limit.isdigit() or len(answer) <= int(limit)

    def write(self, answer: Answer) -> bool:
        if self.kind == "checkbox":
            assert isinstance(answer, list)
            # 先取消过期选项，避免中途超出最多可选数量。
            for wanted in (False, True):
                for name, (control, label) in zip(self.options, self.controls):
                    if (name in answer) == wanted and control.is_selected() != wanted:
                        before_action()
                        label.click()
            return set(self.current()) == set(answer)
        if self.current() == answer:
            return True
        before_action()
        if self.kind == "radio":
            self.controls[self.options.index(answer)][1].click()
        elif self.kind == "select":
            Select(self.field).select_by_visible_text(answer)
        else:
            # 受控文本框清空后可能被框架恢复旧值。直接选中并替换，不经过空白状态。
            if self.current():
                self.field.send_keys(Keys.CONTROL, "a", Keys.NULL, answer)
            else:
                self.field.send_keys(answer)
        return self.current() == answer


def clean(text: str) -> str:
    return " ".join(text.split()).rstrip("*").strip()


def group_title(dialog: WebElement, group: WebElement, names: set[str], size: int) -> str:
    legends = group.find_elements(By.XPATH, "./legend")
    if legends:
        return clean(legends[0].text) if len(legends) == 1 else ""
    if group.get_attribute("aria-labelledby") or group.get_attribute("aria-label"):
        return clean(field_prompt(dialog, group))
    # 新版把题干放在题组前的段落，可能重复在每个选项的 aria-label 上。
    nodes = group.find_elements(By.XPATH, "./preceding-sibling::*[1][self::p] | ./p[1]")
    if not nodes:
        nodes = group.find_elements(By.XPATH, "../preceding-sibling::*[1][self::p]")
    titles = {clean(n.text) for n in nodes if n.is_displayed() and clean(n.text)}
    if len(names) == 1 and "" not in names and size > 1:
        titles.update(names)
    return titles.pop() if len(titles) == 1 else ""


# 一次快照读取整组。选项文字只能来自这个控件的标签或仅含该控件的行。
# 部分站点的 input.value 恒为 on，aria-label 又是整道题，二者都不能用作选项。
OPTION_ROWS = """
const group = arguments[0], kind = arguments[1];
const selector = 'input[type=radio],input[type=checkbox]';
return Array.from(group.querySelectorAll(selector), f => {
    const labels = Array.from(f.labels || []).filter(l => group.contains(l));
    if (f.type !== kind || f.matches(':disabled') || labels.length !== 1) return null;
    const label = labels[0];
    let text = label.innerText.trim();
    const rect = label.getBoundingClientRect();
    const target = rect.width && rect.height ? label : f;
    for (let row = f.parentElement; !text && row && row !== group; row = row.parentElement) {
        if (row.querySelectorAll('input,textarea,select').length !== 1) break;
        text = row.innerText.trim();
    }
    return [f, target, text, f.getAttribute("aria-label") || ""];
});
"""


def read_question(dialog: WebElement, field: WebElement, kind: str) -> Question:
    if not field.is_enabled():
        raise ValueError("字段不可编辑")
    if kind in {"radio", "checkbox"}:
        groups = field.find_elements(By.XPATH, './ancestor::*[self::fieldset or @role="radiogroup" or @role="group"][1]')
        if not groups:
            raise ValueError("没有独立选项组")
        group = groups[0]
        rows = group.parent.execute_script(OPTION_ROWS, group, kind)
        if not rows or not all(rows):
            raise ValueError("题组控件不一致或没有唯一标签")
        title = group_title(dialog, group, {clean(row[3]) for row in rows}, len(rows))
        if kind == "checkbox" and len(rows) == 1:
            raise ValueError("单独勾选或声明需人工确认")
        controls = [(row[0], row[1]) for row in rows]
        labels = [" ".join(row[2].split()) for row in rows]
        return Question(title, kind, field, labels, controls)
    if kind not in {"select-one", "text", "number", "textarea", "url"}:
        raise ValueError("不支持的输入控件")
    title = clean(field_prompt(dialog, field))
    options = []
    if kind == "select-one":
        kind = "select"
        options = field.parent.execute_script("""
            return Array.from(arguments[0].options).filter(o => !o.matches(':disabled'))
                .map(o => o.text.trim()).filter(s => s && !/^(select (an? )?option|please select|请选择|請選擇)$/i.test(s))
        """, field)
    return Question(title, kind, field, options, [])


def contact_fields(dialog: WebElement, fields: list[WebElement], types: list[str],
                   resolver: Resolver | None, errors: list[str]) -> list[WebElement]:
    """保留预填的电话、邮箱和区号，姓名及附加问题仍由通用流程核对。"""
    remaining = []
    if types.count("tel") != 1:
        errors.append("联系电话字段不唯一")
        return remaining
    for field, kind in zip(fields, types):
        title = clean(field_prompt(dialog, field))
        name = OPTIONAL.sub("", title).strip()
        contact = kind in {"tel", "email"} or (kind == "select-one" and re.fullmatch(
            r"(?:email(?: address)?|phone country code|country code|mobile phone country code|)", name, re.I))
        if contact:
            if not (field.get_attribute("value") or "").strip():
                errors.append(f"{kind} · 联系方式未预填")
            continue
        if kind == "text":
            if re.fullmatch(r"middle name|city(?: of residence)?|location(?: \(city\))?", name, re.I):
                if not field.get_attribute("value") and (field.get_attribute("required")
                                                         or field.get_attribute("aria-required") == "true"):
                    errors.append(f"{title} · 必填联系方式缺失")
                continue
            # 无个人答题器的离线预览只核实旧值，不改写用户身份。
            if resolver is None and re.fullmatch(r"(first|last|full|given|family) name", name, re.I):
                if not field.get_attribute("value"):
                    errors.append(f"{title} · 姓名未预填")
                continue
        remaining.append(field)
    return remaining


def plan_fields(dialog: WebElement, questions: list[Question], answers: dict[str, Answer],
                resolver: Resolver | None, errors: list[str],
                report: Callable[[str], None] | None) -> list[tuple[Question, Answer]]:
    planned = []
    for q in questions:
        spec = q.describe(dialog)
        # 身份字段只用最新本机资料，防止旧岗位的英文名覆盖偏好。
        identity = re.search(r"\bname\b|surname|姓名|^(姓|名)$", q.title, re.I)
        value = None
        if not identity:
            value = (answers.lookup(q.title, q.kind, q.options) if isinstance(answers, ConfirmedAnswers)
                     else answers.get(q.title))
        source = "已确认缓存"
        if value is None and resolver:
            source = "答题器"
            if isinstance(resolver, FieldResolver):
                value = resolver.answer_field(spec)
            else:
                value = resolver(q.title, q.options, q.kind)
        if q.valid(value) and (not isinstance(value, str) or spec.accepts_text(value)):
            planned.append((q, value))
            outcome = source + "已匹配"
        elif spec.required is False and q.blank():
            outcome = "选填留空"
            if report:
                report(f"{q.kind} · {outcome} · {q.title[:100]}")
        else:
            outcome = "缺少可核实的答案" if value is None else "选项、格式或长度不匹配"
            if spec.required is False:
                outcome = "已有预填内容无法核实"
            errors.append(f"{q.kind} · {q.title[:120]} · {outcome}")
        if isinstance(resolver, FieldResolver):
            resolver.record(spec, outcome)
    return planned


def complete_step(dialog: WebElement, answers: dict[str, Answer], resume: bool,
                  resolver: Resolver | None = None, issues: list[str] | None = None,
                  expected: list[tuple[Question, Answer]] | None = None,
                  report: Callable[[str], None] | None = None) -> bool:
    """整页识别、整页决策、最后才写入并回读，任何未知必填项都阻止 Next。"""
    errors = issues if issues is not None else []
    fields = dialog.find_elements(By.CSS_SELECTOR, 'input:not([type=hidden]):not([type=file]),select,textarea')
    if resume:
        from src.linkedin.scraper import resume_rows
        radios = [r for _, r, _ in resume_rows(dialog)]
        return all(field in radios for field in fields)
    if not fields:
        errors.append("未发现可识别控件")
        return False
    types = [field.get_attribute("type") for field in fields]
    if "tel" in types:
        fields = contact_fields(dialog, fields, types, resolver, errors)
        if not fields:
            return not errors
        types = [field.get_attribute("type") for field in fields]
    questions: dict[str, Question] = {}
    processed = []
    for index, (field, kind) in enumerate(zip(fields, types), 1):
        if field in processed:
            continue
        try:
            q = read_question(dialog, field, kind)
        except ValueError as exc:
            spec = Question(clean(field_prompt(dialog, field)), kind, field, [], []).describe(dialog)
            optional = (spec.required is False and kind in {"checkbox", "date", "url"}
                        and not field.is_selected() and (kind == "checkbox" or not field.get_attribute("value")))
            if isinstance(resolver, FieldResolver):
                resolver.record(spec, "选填留空" if optional else str(exc))
            if not optional:
                errors.append(f"控件 {index} · {kind} · {exc}")
            continue
        processed.extend(c for c, _ in q.controls)
        if not q.title or q.title in questions:
            errors.append(f"控件 {index} · {kind} · 题干缺失或重复")
        elif "" in q.options or len(set(q.options)) != len(q.options):
            errors.append(f"控件 {index} · 选项缺失或重复")
        else:
            questions[q.title] = q
    planned = plan_fields(dialog, list(questions.values()), answers, resolver, errors, report)
    if errors:
        return False
    for q, value in planned:
        try:
            previous = q.current() if report else None
            verified = q.write(value)
        except (ElementNotInteractableException, ElementClickInterceptedException, NoSuchElementException):
            errors.append(f"{q.kind} · {q.title[:120]} · 选项缺失或无法交互，未重复点击")
            return False
        if not verified:
            errors.append(f"{q.kind} · {q.title[:120]} · 写入后回读不一致")
            return False
        if report:
            unchanged = set(previous) == set(value) if q.kind == "checkbox" else previous == value
            action = "保留原选项" if unchanged else "已填写并核对"
            report(f"{q.kind} · {action} · {q.title[:100]}")
    if expected is not None:
        # 保留已经核准的计划，不能把延迟回滚后的页面值当成新答案。
        expected.extend(planned)
    return not errors
