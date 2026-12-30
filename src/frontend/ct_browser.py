"""CTgoodjobs 使用独立的项目 Chrome 配置，不连接日常浏览器或读取其他配置的登录数据。"""
from pathlib import Path
import subprocess
import time
from urllib.parse import urlsplit

from selenium import webdriver
from selenium.webdriver.remote.webdriver import WebDriver

from src.frontend.ctgoodjobs import search_url


def open_ct(*, headless: bool = False) -> WebDriver:
    from src.live_cli import _resolve_chrome_service

    options = webdriver.ChromeOptions()
    options.add_argument("--user-data-dir=" + str(Path("chrome_profile/ctgoodjobs").resolve()))
    options.add_argument("--window-size=1320,920")
    options.add_argument("--disable-notifications")
    options.add_argument("--no-first-run")
    if headless:
        options.add_argument("--headless=new")
    service = _resolve_chrome_service()
    service.creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    driver = webdriver.Chrome(service=service, options=options)
    driver.set_page_load_timeout(40)
    return driver


def weekly(keyword: str) -> str:
    return search_url(keyword) + "?post_date=3"


def login_check() -> None:
    """只等用户在专用窗口自行登录。观察公开导航，绝不记录登录页面内容。"""
    root = Path("log/ctgoodjobs")
    root.mkdir(parents=True, exist_ok=True)
    with open_ct() as driver:
        driver.get(weekly("AI Engineer"))
        last = ""
        for _ in range(900):
            if not driver.window_handles:
                return
            driver.switch_to.window(driver.window_handles[-1])
            url = urlsplit(driver.current_url)
            if url.hostname not in ("jobs.ctgoodjobs.hk", "www.ctgoodjobs.hk"):
                time.sleep(2)
                continue
            state = driver.execute_script("""
                const txt=document.body?.innerText || '';
                if(document.querySelector('input[type=password]') && !document.querySelector('.jc-position'))return 'login';
                if(document.querySelector('#challenge-form') || /just a moment|请稍候|請稍候/i.test(document.title))return 'blocked';
                if(!document.querySelector('.jc-position'))return 'account';
                if(/(^|\\n) *(login|log in|sign in|登入) *(\\n|$)/i.test(txt))return 'logged_out';
                return 'check_search';
            """)
            if state != last:
                print(state, flush=True)
                last = state
            if state == 'check_search':
                time.sleep(3)
                if driver.current_url == url.geturl() and driver.execute_script("return !!document.querySelector('.jc-position')"):
                    driver.save_screenshot(str(root / "session-search.png"))
                    print("search_ready", flush=True)
                    return
            time.sleep(2)


if __name__ == "__main__":
    login_check()
