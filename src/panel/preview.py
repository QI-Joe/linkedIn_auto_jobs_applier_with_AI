"""只在工作线程内按需截图。HTTP 线程不能取得浏览器句柄或操作页面。"""
from datetime import datetime
from threading import Lock, Timer
import time
from urllib.parse import urlsplit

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
        # 只读专用浏览器的招聘页视口，拒绝登录、验证及跳转页面。
        try:
            url = driver.current_url
            page = urlsplit(url)
            if page.scheme != "https" or page.netloc != self.host:
                return
            job_path = page.path.startswith(("/job/", "/jobs/"))
            if self.host == "hk.jobsdb.com" and page.path.endswith("-jobs"):
                job_path = True
            if not job_path:
                return
            if driver.find_elements(By.CSS_SELECTOR, 'input[type=password],iframe[src*="captcha"]'):
                return
            image = driver.execute_cdp_cmd("Page.captureScreenshot", {
                "format": "jpeg", "quality": 55, "captureBeyondViewport": False
            }).get("data")
            if not image or driver.current_url != url:
                return
        except WebDriverException:
            return  # 预览失败不能影响投递，也不能触发页面重试。
        with self.lock:
            if generation != self.generation or time.monotonic() >= self.until:
                return
            self.generation += 1
            self.frame = dict(image=image, caption=caption, time=datetime.now().strftime("%H:%M:%S"))
            if self.timer:
                self.timer.cancel()
            self.timer = Timer(6, self.expire, args=(self.generation,))
            self.timer.daemon = True
            self.timer.start()
