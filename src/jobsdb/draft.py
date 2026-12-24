"""共享的草稿操作。只填写经过明确确认且能回读的选项。"""
from collections.abc import Callable
from pathlib import Path
import re

from selenium.webdriver.common.keys import Keys

from lxml import html
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import Select, WebDriverWait

from src.jobsdb.jobsdb_easy_applier import JobsDBEasyApplier
from src.jobsdb.preparation import fill_questions
from src.jobsdb.scraper import apply_link, attachments_visible, checked_continue, detail_panel, profile_visible, step
from src.utils.job import Job
from src.utils.interaction import before_action


def pick_answers(questions: list[dict], answers: dict) -> list[list[str]]:
    """完成全部校验后才开始填写，禁止猜选项或复用别的岗位的答案。"""
    if not questions or len({q["question"] for q in questions}) != len(questions):
        raise ValueError("题干不唯一或缺失")
    result = []
    for q in questions:
        value = answers.get(q["question"])
        labels = value if isinstance(value, list) else [value]
        if q["type"] in {"text", "textarea", "number"}:
            # 限制可写字段和输入字符，避免把特殊键或换行解释成确认操作。
            if (not q["field"].startswith("questionnaire.") or not q["question"] or q["options"]
                    or not isinstance(value, str) or not value.strip() or not value.isprintable()
                    or re.search(r"[\ue000-\uf8ff]", value)
                    or q["type"] == "number" and not re.fullmatch(r"\d+(?:\.\d+)?", value)
                    or q.get("maxlength", "").isdigit() and len(value.encode("utf-16-le")) // 2 > int(q["maxlength"])):
                raise ValueError("雇主文本或数字回答与字段不匹配")
            result.append([value])
            continue
        if (not q["question"] or not q["field"].startswith("questionnaire.")
                or q["type"] not in {"select", "radio", "checkbox"} or not labels
                or q["type"] != "checkbox" and len(labels) != 1
                or any(not isinstance(v, str) or q["options"].count(v) != 1 for v in labels)
                or len(set(labels)) != len(labels)):
            raise ValueError("答案不完整或不匹配")
        if len(labels) > 1 and any(v.casefold() in {"none of these", "none of the above"} for v in labels):
            raise ValueError("互斥选项不能同时选中")
        result.append(labels)
    return result


def fill_confirmed(driver: WebDriver, job_id: str, page: str, form: WebElement,
                   questions: list[dict], answers: dict) -> Callable[[], None]:
    choices = pick_answers(questions, answers)
    for q, selected in zip(questions, choices):
        if step(driver, job_id) != page:
            raise ValueError("页面已改变，停止填写")
        controls = form.find_elements(By.NAME, q["field"])
        if q["type"] in {"text", "textarea", "number"}:
            if len(controls) != 1 or not controls[0].is_enabled() or not controls[0].is_displayed():
                raise ValueError("雇主文本控件不可写或不唯一")
            field = controls[0]
            if field.get_attribute("readonly") or field.get_attribute("type") != q["type"]:
                raise ValueError("雇主文本控件类型变化或只读")
            if field.get_property("value") != selected[0]:
                before_action()
                field.send_keys(Keys.CONTROL, "a", Keys.NULL, selected[0])
            if field.get_property("value") != selected[0] or field.get_property("validationMessage"):
                raise ValueError("雇主文本或数字回答未通过回读")
            continue
        if q["type"] == "select" and len(controls) == 1:
            selector = Select(controls[0])
            before_action()
            selector.select_by_visible_text(selected[0])
            if selector.first_selected_option.text.strip() != selected[0]:
                raise ValueError("页面未确认下拉答案")
            continue
        if len(controls) != len(q["options"]):
            raise ValueError("表单控件数目变化")
        labels = {el.get_attribute("for"): el for el in form.find_elements(By.CSS_SELECTOR, "label[for]")}
        for control, option in zip(controls, q["options"]):
            label = labels.get(control.get_attribute("id"))
            if not label or " ".join(label.text.split()) != " ".join(option.split()):
                raise ValueError("页面上的选项已改变")
            if control.is_selected() != (option in selected) and (q["type"] == "checkbox" or option in selected):
                before_action()
                label.click()
        if [c.is_selected() for c in controls] != [opt in selected for opt in q["options"]]:
            raise ValueError("页面未确认选项")
    print("已回读确认答案", len(questions))

    def verify_answers() -> None:
        # 等 Continue 就绪后在新表单重读，合法的默认值也可能与确认答案不同。
        forms = [item for item in driver.find_elements(By.TAG_NAME, "form") if item.is_displayed()]
        if len(forms) != 1:
            raise ValueError("无法确认当前雇主表单")
        current = forms[0]
        latest = fill_questions(html.fromstring(current.get_attribute("outerHTML")), {})
        if latest != questions:
            raise ValueError("雇主题干或选项已改变，需重新核对")
        for q, expected in zip(questions, choices):
            fields = current.find_elements(By.NAME, q["field"])
            if q["type"] in {"text", "textarea", "number"} and len(fields) == 1:
                actual = [fields[0].get_property("value")]
            elif q["type"] == "select" and len(fields) == 1:
                actual = [option.text.strip() for option in Select(fields[0]).all_selected_options]
            else:
                if len(fields) != len(q["options"]):
                    raise ValueError("雇主问题控件数量已改变")
                actual = [label for field, label in zip(fields, q["options"]) if field.is_selected()]
            if sorted(actual) != sorted(expected):
                raise ValueError("页面重绘后答案已改变，未继续")

    return verify_answers


def open_draft(bot: JobsDBEasyApplier, job: Job) -> None:
    driver = bot.driver
    job_id = job.get_platform_data("job_id")
    # 职位详情有时先于账号的已投状态渲染。每次重新定位，禁止重复点击。
    def ready(browser: WebDriver) -> WebElement | bool:
        panel = detail_panel(browser)
        link = apply_link(panel) if panel else None
        return link if bot._confirmed_button(link, job_id) else False
    before_action()
    link = WebDriverWait(driver, 12).until(ready)
    existing = set(driver.window_handles)
    link.click()
    WebDriverWait(driver, 20).until(lambda d: set(d.window_handles) != existing or "/apply" in d.current_url)
    tabs = set(driver.window_handles) - existing
    if len(tabs) == 1:
        driver.switch_to.window(tabs.pop())
    if len(tabs) > 1 or step(driver, job_id) != "":
        raise ValueError("未进入目标职位附件页")
    bot._application_job_id = job_id


def advance_profile(driver: WebDriver, job_id: str) -> None:
    wait = WebDriverWait(driver, 40, ignored_exceptions=(StaleElementReferenceException,))
    wait.until(lambda d: step(d, job_id) == "/profile" and profile_visible(d))
    print("资料页已加载，不更改个人档案")
    checked_continue(driver, job_id, "/profile")
    wait.until(lambda d: step(d, job_id) == "/review" or d.find_elements(By.CSS_SELECTOR, '[role=dialog]'))
    if step(driver, job_id) != "/review":
        raise ValueError("个人资料页有确认弹窗，停止自动操作")
    wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, 'button[data-testid="review-submit-application"]'))
    wait.until(lambda d: d.find_elements(By.CSS_SELECTOR, '[data-testid="resume-upload"], [data-testid="edit-resume"]'))


def check_profile(driver: WebDriver, job_id: str, resume: Path, letter: Path) -> None:
    advance_profile(driver, job_id)
    print("已到审阅页，未点击提交。两份文件名回显", attachments_visible(driver, resume.name, letter.name))
    print("审阅页文件标志", [el.get_attribute("data-testid") for el in driver.find_elements(
        By.CSS_SELECTOR, '[data-testid^="cover-letter-"], [data-testid^="resume-"]')])
    if not attachments_visible(driver, resume.name, letter.name):
        raise ValueError("未确认两份文件的回显")
