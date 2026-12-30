"""只复用可追溯到本机文件的 JobsDB 简历。网站不会主动去重。"""
from collections import Counter
from collections.abc import Callable
import json
from pathlib import Path
import re

from selenium.common.exceptions import TimeoutException, StaleElementReferenceException, NoSuchElementException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support.ui import WebDriverWait

from src.jobsdb.resume_verification import verify_pdf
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


def resume_rows(driver: WebDriver, name: str | None) -> dict[str, tuple]:
    """同名简历只能按表单文件 UUID 识别，不能按显示顺序、文件名或控件 ID 猜测。"""
    rows = {}
    for label in driver.find_elements(By.CSS_SELECTOR, "label[for]"):
        text = label.text.strip()
        if name is not None and text != name:
            continue
        if name is None and not text.lower().endswith(".pdf"):
            continue
        radio = driver.find_element(By.ID, label.get_attribute("for"))
        if name is None and not (radio.get_attribute("name") or "").startswith("document-select-"):
            continue
        key = radio.get_attribute("value") or ""
        if (radio.get_attribute("type") != "radio" or not radio.is_enabled()
                or not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", key)
                or key in rows):
            raise CacheConflict("无法核实站内同名简历的文件编号")
        rows[key] = (label, radio)
    return rows


def select_or_upload(driver: WebDriver, source: Path, upload: Callable[[], None], cache_only: bool,
                     root: Path, *, allow_renamed: bool = False) -> str:
    name = resume_name(source)
    if source.name != name:
        raise CacheConflict("简历外发文件名未规范化")
    record = UploadRecord("jobsdb", source, root)
    # 仅文本求职信工作台支持将站内原名带到最终审阅页。
    lookup = None if allow_renamed and name == "Resume.pdf" else name
    # 站点可先显示旧的默认项。一个 UUID 不得重复登记给另一份 PDF。
    occupied = set()
    for entry in record.path.parent.glob("*.json"):
        if entry != record.path:
            other = json.loads(entry.read_text(encoding="utf8")).get("document_id")
            if other:
                occupied.add(other)
    transient = (CacheConflict, StaleElementReferenceException, NoSuchElementException)
    previous: set[str] | None = None
    key = record.identifier()
    if key and key in occupied:
        raise CacheConflict("同一站内编号关联多个本地版本，请下载原件核实后修正缓存")
    expect_existing = lookup is None and (bool(occupied) or record.path.exists())

    def stable(browser: WebDriver) -> tuple[dict[str, tuple]] | None:
        # 等账号列表连续两次一致，避免把延迟出现的旧文件误认成本次上传。
        nonlocal previous
        try:
            current = resume_rows(browser, lookup)
        except transient:
            previous = None
            return None
        # 进入申请页时表单先挂载，用户文件列表可能晚数秒才到。连续空列表不能证明已加载。
        if expect_existing and not current:
            previous = None
            return None
        if previous == current.keys():
            return (current,)
        previous = set(current)
        return None

    try:
        rows, = WebDriverWait(driver, 25 if expect_existing else 10).until(stable)
    except TimeoutException:
        raise CacheConflict("站内简历列表尚未稳定，未上传") from None
    if lookup is None and key not in rows:
        # 名称和列表位置都不是内容凭据。只用本人下载的 PDF 恢复丢失的映射。
        for candidate in rows.keys() - occupied:
            if not verify_pdf(driver, candidate, source):
                continue
            refreshed = resume_rows(driver, lookup)
            if refreshed.keys() != rows.keys():
                raise CacheConflict("下载核对期间简历列表发生变化，未改动登记")
            if not record.path.exists():
                record.reserve()
            record.confirm(candidate)
            key, rows = candidate, refreshed
            break
    if lookup is None and not key and record.path.exists():
        raise CacheConflict("上次上传未确认，未找到内容一致的站内 PDF，已阻止重复上传")
    if not key and record.path.exists() and source.name == "Resume.pdf":
        # 上次上传成功但未捕捉到编号时，只检查未绑定的同名文件。禁止再次上传。
        for candidate in rows.keys() - occupied:
            if verify_pdf(driver, candidate, source):
                record.confirm(candidate)
                key = candidate
                rows = resume_rows(driver, lookup)
                break
        if not key:
            raise CacheConflict("上次上传未确认，未找到内容一致的站内 PDF，已阻止重复上传")
    if key:
        if key not in rows:
            # 附件页先渲染上传按钮，随后才加载账号已有简历。这里只等待原编号。
            try:
                rows = WebDriverWait(driver, 10, ignored_exceptions=transient).until(
                    lambda d: current if key in (current := resume_rows(d, lookup)) else False)
            except TimeoutException:
                raise CacheConflict("未找到已登记的简历版本，已阻止重复上传") from None
        label, radio = rows[key]
        if not radio.is_selected():
            before_action()
            label.click()
        WebDriverWait(driver, 8, ignored_exceptions=transient).until(lambda d: selected_id(d, lookup) == key)
        return key
    if cache_only:
        raise CacheConflict("站内未找到唯一可核验的简历，未上传")
    if lookup is None and resume_rows(driver, lookup).keys() != rows.keys():
        raise CacheConflict("核对期间站内列表变化，未上传")
    before_action()
    record.reserve()
    upload()
    # 仅绑定刚刚增加且被选中的文件。之前已存在的同名文件不能用作本次上传凭据。
    def uploaded(browser: WebDriver) -> str:
        current = resume_rows(browser, lookup)
        added = current.keys() - rows.keys() - occupied
        if len(added) == 1 and rows.keys() <= current.keys():
            candidate = next(iter(added))
            if current[candidate][1].is_selected() and selected_id(browser, name) == candidate:
                return candidate
        return ""

    try:
        key = WebDriverWait(driver, 20, ignored_exceptions=transient).until(uploaded)
    except TimeoutException:
        raise CacheConflict("已尝试上传 Resume.pdf，但没有确认新文件编号，已阻止重复上传") from None
    if key in occupied:
        raise CacheConflict("上传后取得的编号已对应其他版本，未登记")
    record.confirm(key)
    return key


def selected_id(driver: WebDriver, name: str | None) -> str:
    chosen = [key for key, (_, radio) in resume_rows(driver, name).items() if radio.is_selected()]
    return chosen[0] if len(chosen) == 1 else ""
