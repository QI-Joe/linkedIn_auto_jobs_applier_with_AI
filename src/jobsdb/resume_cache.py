"""只复用可追溯到本机文件的 JobsDB 简历。网站不会主动去重。"""
from collections import Counter
from collections.abc import Callable
from pathlib import Path
import re

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support.ui import WebDriverWait

from src.preparation.attachments import CacheConflict, UploadRecord, resume_name
from src.preparation.materials import digest
from src.utils.interaction import before_action


def match_cached(source: Path, archive: Path, names: list[str]) -> Path | None:
    """站内没有内容摘要，用唯一版本名关联历史副本，再与当前简历逐字节比对摘要。"""
    counts = Counter(names)
    checksum = digest(source)
    for name in names:
        match = re.fullmatch(r"Resume-([a-zA-Z0-9_-]+)\.(pdf|docx)", name)
        if not match or counts[name] != 1:
            continue
        candidate = archive / ("job-" + match[1]) / name
        if (candidate.is_file() and not candidate.is_symlink()
                and candidate.resolve().is_relative_to(archive.resolve()) and digest(candidate) == checksum):
            return candidate
    return None


def resume_rows(driver: WebDriver, name: str) -> dict[str, tuple]:
    """同名简历只能按表单文件 UUID 识别，不能按显示顺序、文件名或控件 ID 猜测。"""
    rows = {}
    for label in driver.find_elements(By.CSS_SELECTOR, "label[for]"):
        if label.text.strip() != name:
            continue
        radio = driver.find_element(By.ID, label.get_attribute("for"))
        key = radio.get_attribute("value") or ""
        if (radio.get_attribute("type") != "radio" or not radio.is_enabled()
                or not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", key)
                or key in rows):
            raise CacheConflict("无法核实站内同名简历的文件编号")
        rows[key] = (label, radio)
    return rows


def select_or_upload(driver: WebDriver, source: Path, upload: Callable[[], None], cache_only: bool,
                     root: Path) -> str:
    name = resume_name(source)
    if source.name != name:
        raise CacheConflict("简历外发文件名未规范化")
    record = UploadRecord("jobsdb", source, root)
    rows = resume_rows(driver, name)
    key = record.identifier()
    if key:
        if key not in rows:
            raise CacheConflict("未找到已登记的简历版本，已阻止重复上传")
        label, radio = rows[key]
        if not radio.is_selected():
            before_action()
            label.click()
        WebDriverWait(driver, 8).until(lambda d: selected_id(d, name) == key)
        return key
    if cache_only:
        raise CacheConflict("站内未找到唯一可核验的简历，未上传")
    before_action()
    record.reserve()
    upload()
    # 仅绑定刚刚增加且被选中的文件。之前已存在的同名文件不能用作本次上传凭据。
    def uploaded(browser: WebDriver) -> str:
        current = resume_rows(browser, name)
        added = current.keys() - rows.keys()
        if len(added) == 1 and rows.keys() <= current.keys():
            candidate = next(iter(added))
            if current[candidate][1].is_selected() and sum(r.is_selected() for _, r in current.values()) == 1:
                return candidate
        return ""

    try:
        key = WebDriverWait(driver, 12).until(uploaded)
    except TimeoutException:
        raise CacheConflict("已尝试上传 Resume.pdf，但没有确认新文件编号，已阻止重复上传") from None
    record.confirm(key)
    return key


def selected_id(driver: WebDriver, name: str) -> str:
    chosen = [key for key, (_, radio) in resume_rows(driver, name).items() if radio.is_selected()]
    return chosen[0] if len(chosen) == 1 else ""
