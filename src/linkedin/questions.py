"""仅按岗位专属的确认表填写标准控件，未知问题交给人工。"""
from collections.abc import Callable
import json
import unicodedata
from pathlib import Path

from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import Select


def plain_text(value: str) -> bool:
    # WebDriver 会把私用区字符解释成 Enter 等特殊按键。
    return bool(value.strip()) and value.isprintable() and all(unicodedata.category(c) != "Co" for c in value)


def load_answers(path: Path | None, job_id: str) -> dict[str, str]:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("platform") != "linkedin" or data.get("job_id") != job_id:
        raise ValueError("确认表的平台或职位 ID 不一致")
    answers = data.get("answers")
    if not isinstance(answers, dict) or not all(
        isinstance(k, str) and k.strip() and isinstance(v, str) and plain_text(v)
        for k, v in answers.items()
    ):
        raise ValueError("请以准确题干和非空单行文字提供已确认答案")
    return answers


def label_for(container: WebElement, field: WebElement) -> WebElement | None:
    key = field.get_attribute("id")
    labels = [el for el in container.find_elements(By.TAG_NAME, "label")
              if key and el.get_attribute("for") == key and el.is_displayed()]
    return labels[0] if len(labels) == 1 else None


Resolver = Callable[[str, list[str], str], str | list[str] | None]


def complete_step(dialog: WebElement, answers: dict[str, str], resume: bool,
                  resolver: Resolver | None = None) -> bool:
    """先核实整页有唯一答案才填写。不改联系方式、勾选声明或猜测问题。"""
    fields = dialog.find_elements(By.CSS_SELECTOR, 'input:not([type=hidden]):not([type=file]),select,textarea')
    if not fields:
        return True
    types = [field.get_attribute("type") for field in fields]
    if "tel" in types:
        return (types.count("tel") == 1 and types.count("select-one") <= 2
                and all(t in {"tel", "select-one", "email"} for t in types)
                and all(field.get_attribute("value") for field in fields))
    if resume:
        # 简历卡片的单选按钮由附件核验器单独处理。
        from src.linkedin.scraper import resume_rows
        radios = [r for _, r, _ in resume_rows(dialog)]
        return all(field in radios for field in fields)

    answers = dict(answers)
    planned = {}
    for field, kind in zip(fields, types):
        if not field.is_enabled():
            return False
        if kind in {"radio", "checkbox"}:
            groups = field.find_elements(By.XPATH, "./ancestor::fieldset[1]")
            if not groups:
                return False
            legends = groups[0].find_elements(By.XPATH, "./legend")
            if len(legends) != 1:
                return False
            prompt = legends[0].text.strip()
            choice = label_for(groups[0], field)
            if not choice:
                return False
            # 每组只处理一次。重复题干和重复选项均拒绝。
            radios = groups[0].find_elements(By.CSS_SELECTOR, f'input[type="{kind}"]')
            if not radios:
                return False
            if field != radios[0]:
                continue
            options = [(r, label_for(groups[0], r)) for r in radios]
            if kind == "checkbox":
                if not resolver or prompt in answers or prompt in planned or any(not label for _, label in options):
                    return False
                labels = [label.text.strip() for _, label in options]
                selected = resolver(prompt, labels, kind)
                if not isinstance(selected, list) or not selected or len(set(labels)) != len(labels):
                    return False
                if not set(selected).issubset(labels):
                    return False
                planned[prompt] = (kind, options, selected)
                continue
            if prompt not in answers and resolver:
                value = resolver(prompt, [label.text.strip() for _, label in options if label], "radio")
                if isinstance(value, str):
                    answers[prompt] = value
            if prompt not in answers:
                return False
            matches = [(r, label) for r, label in options if label and label.text.strip() == answers[prompt]]
            if len(matches) != 1:
                return False
            field, target = matches[0]
        elif kind in {"select-one", "text", "number", "textarea"}:
            label = label_for(dialog, field)
            if not label:
                return False
            prompt = label.text.strip()
            if prompt not in answers and resolver and kind in {"select-one", "number"}:
                choices = [o.text.strip() for o in Select(field).options if o.is_enabled()] if kind == "select-one" else []
                value = resolver(prompt, choices, "select" if kind == "select-one" else "number")
                if isinstance(value, str):
                    answers[prompt] = value
            if prompt not in answers:
                return False
            target = None
            if kind == "select-one":
                matches = [o for o in Select(field).options if o.text.strip() == answers[prompt] and o.is_enabled()]
                if len(matches) != 1:
                    return False
                target = matches[0]
        else:
            return False
        if prompt in planned:
            return False
        planned[prompt] = (kind, field, target)
    for prompt, (kind, field, target) in planned.items():
        if kind == "checkbox":
            for control, label in field:
                wanted = label.text.strip() in target
                if control.is_selected() != wanted:
                    label.click()
                if control.is_selected() != wanted:
                    return False
        elif kind == "radio":
            if not field.is_selected():
                target.click()
            if not field.is_selected():
                return False
        elif kind == "select-one":
            target.click()
            if not target.is_selected():
                return False
        else:
            field.clear()
            field.send_keys(answers[prompt])
            if field.get_attribute("value") != answers[prompt]:
                return False
    return True
