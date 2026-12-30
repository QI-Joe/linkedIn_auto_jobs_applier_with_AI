"""只在工作线程内按需截图。HTTP 线程不能取得浏览器句柄或操作页面。"""
from base64 import b64decode
from datetime import datetime
from pathlib import Path
from threading import Lock, Timer
import time
from urllib.parse import parse_qs, urlsplit

from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver


class Preview:
    def __init__(self, platform: str) -> None:
        self.host = {"linkedin": "www.linkedin.com", "jobsdb": "hk.jobsdb.com"}[platform]
        self.lock = Lock()
        self.until = 0.0
        self.frame: dict[str, str] = {}
        self.timer: Timer | None = None
        self.generation = 0
        self.job_id = ""
        self.token = ""

    def bind(self, job_id: str = "", token: str = "") -> None:
        """在任务锁内切换岗位或审批。保留预览开关，废弃旧截图和正在传输的捕获。"""
        with self.lock:
            self.job_id = job_id
            self.token = token
            self.generation += 1
            self.frame = {}
            if self.timer:
                self.timer.cancel()
                self.timer = None

    def poll(self) -> dict[str, str]:
        with self.lock:
            now = time.monotonic()
            if now >= self.until:
                self.frame = {}
                self.generation += 1
            self.until = now + 5
            return self.frame

    def clear(self) -> None:
        with self.lock:
            self.generation += 1
            self.until = 0
            self.frame = {}
            if self.timer:
                self.timer.cancel()
                self.timer = None

    def expire(self, generation: int) -> None:
        with self.lock:
            if generation == self.generation:
                self.frame = {}

    def capture(self, driver: WebDriver, caption: str) -> None:
        with self.lock:
            if time.monotonic() >= self.until:
                return
            generation = self.generation
            job_id, token = self.job_id, self.token
        image = self.read_image(driver, job_id if token else "")
        with self.lock:
            if generation != self.generation or time.monotonic() >= self.until:
                return
            self.generation += 1
            if self.timer:
                self.timer.cancel()
                self.timer = None
            if not image:
                self.frame = {}
                return
            self.frame = dict(image=image, caption=caption, time=datetime.now().strftime("%H:%M:%S"),
                              job_id=job_id, token=token)
            self.timer = Timer(6, self.expire, args=(self.generation,))
            self.timer.daemon = True
            self.timer.start()

    def archive(self, driver: WebDriver, batch: str, job_id: str, stage: str) -> bool:
        """程序投递失败或成功时保留本机证据，截图失败不能改变提交状态。"""
        if not batch.isalnum() or not job_id.isdigit() or stage not in {"failure", "receipt", "unknown", "detail"}:
            return False
        try:
            data = self.read_image(driver, job_id, search_detail=stage == "detail")
            if not data:
                return False
            root = Path(__file__).resolve().parents[2] / "log" / "receipts" / batch
            root.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%H%M%S%f")
            (root / f"{job_id}-{stage}-{stamp}.jpg").write_bytes(b64decode(data, validate=True))
            return True
        except (OSError, ValueError, WebDriverException, KeyError, TypeError):
            return False

    def read_image(self, driver: WebDriver, approval_job: str, *, search_detail: bool = False) -> str | None:
        # 只读专用浏览器的招聘页视口，拒绝登录、验证及跳转页面。
        try:
            url = driver.current_url
            page = urlsplit(url)
            if page.scheme != "https" or page.netloc != self.host:
                return None
            if search_detail:
                if (self.host != "www.linkedin.com" or page.path.rstrip("/") != "/jobs/search-results"
                        or parse_qs(page.query, keep_blank_values=True).get("currentJobId") != [approval_job]):
                    return None
            elif approval_job and page.path.rstrip("/") not in {
                    f"/jobs/view/{approval_job}", f"/jobs/view/{approval_job}/apply"}:
                return None
            job_path = page.path.startswith(("/job/", "/jobs/"))
            if self.host == "hk.jobsdb.com" and page.path.endswith("-jobs"):
                job_path = True
            if not job_path:
                return None
            if driver.find_elements(By.CSS_SELECTOR, 'input[type=password],iframe[src*="captcha"]'):
                return None
            image = driver.execute_cdp_cmd("Page.captureScreenshot", {
                "format": "jpeg", "quality": 55, "captureBeyondViewport": False
            }).get("data")
            return image if driver.current_url == url else None
        except (WebDriverException, ValueError):
            return None  # 驱动失败或 URL 无法解析时丢弃画面，不重试投递。
