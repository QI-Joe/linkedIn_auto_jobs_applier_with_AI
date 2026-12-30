"""仅用 JobsDB 本人简历的 Download 按钮恢复上传中断的版本，绝不按时间猜测。"""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import pypdfium2 as pdfium
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support.ui import WebDriverWait

from src.preparation.attachments import CacheConflict
from src.preparation.materials import digest
from src.utils.interaction import before_action


def signature(path: Path) -> list[tuple[tuple[float, float], str, str]]:
    """平台会重写 PDF 文件。逐页核对文字、尺寸和两倍分辨率下的全部像素。"""
    if path.stat().st_size > 10_000_000:
        raise CacheConflict("简历过大，无法自动比对")
    pages = []
    with pdfium.PdfDocument(path) as doc:
        if not 1 <= len(doc) <= 15:
            raise CacheConflict("无法核实简历页数")
        for page in doc:
            width, height = page.get_size()
            if not (0 < width <= 1600 and 0 < height <= 1600):
                raise CacheConflict("简历页面大小异常，未继续")
            text = page.get_textpage().get_text_bounded().encode()
            bitmap = page.render(scale=2)
            pages.append(((width, height), sha256(text).hexdigest(), sha256(bitmap.buffer).hexdigest()))
    return pages


def verify_pdf(driver: WebDriver, key: str, source: Path) -> bool:
    """只操作当前职位申请页与精确文件编号对应的菜单，临时目录退出即清理。"""
    url = urlsplit(driver.current_url)
    if (url.scheme != "https" or url.netloc != "hk.jobsdb.com" or "/apply" not in url.path
            or source.name != "Resume.pdf"):
        raise CacheConflict("无法确认当前 JobsDB 简历下载入口")
    try:
        with TemporaryDirectory(dir=source.parent) as tmp:
            driver.execute_cdp_cmd("Browser.setDownloadBehavior",
                                   {"behavior": "allow", "downloadPath": str(Path(tmp).resolve())})
            try:
                before_action()
                driver.find_element(By.ID, "resume-options-" + key).click()
                wait = WebDriverWait(driver, 15)
                button = wait.until(lambda d: d.find_element(By.ID, "resume-download-" + key))
                if button.text.strip() != "Download" or button.tag_name != "button":
                    raise CacheConflict("站内简历菜单不是下载操作")
                before_action()
                button.click()
                # 改过显示名的简历下载时也会改名。独立临时目录只接受本次唯一的 PDF。
                def completed(_: WebDriver) -> Path | None:
                    files = list(Path(tmp).iterdir())
                    if len(files) != 1 or files[0].suffix.lower() != ".pdf":
                        return None
                    file = files[0]
                    return file if file.is_file() and not file.is_symlink() and file.stat().st_size > 0 else None

                file = wait.until(completed)
                return digest(file) == digest(source) or signature(file) == signature(source)
            finally:
                driver.execute_cdp_cmd("Browser.setDownloadBehavior", {"behavior": "default"})
    except (WebDriverException, OSError, pdfium.PdfiumError):
        raise CacheConflict("未能下载并核实站内简历，已阻止重复上传") from None
