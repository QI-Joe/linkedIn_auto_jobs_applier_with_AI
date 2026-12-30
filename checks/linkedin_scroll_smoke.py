"""本地无网络样例。复现第三页语言选项与浮动审阅栏重叠，不进入真实网站。"""
from pathlib import Path
from urllib.parse import quote
import subprocess
from selenium import webdriver
from selenium.webdriver.common.by import By
from src.linkedin.questions import Question
from src.live_cli import _resolve_chrome_service


def main() -> None:
    opts = webdriver.ChromeOptions()
    opts.add_argument("--headless=new")
    opts.add_argument("--disable-background-networking")
    service = _resolve_chrome_service()
    service.creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    root = Path("log/receipts/fixture")
    root.mkdir(exist_ok=True, parents=True)
    names = [f"Option {i}" for i in range(52)]
    names[8], names[11], names[36] = "Chinese", "English", "Mandarin Chinese"
    html = """<meta charset="utf-8"><style>
        body{font:18px Arial;margin:50px}section{width:500px;height:380px;overflow:auto}
        label{display:block;height:32px}footer{position:fixed;top:400px;background:#eef;
        height:60px;width:500px}</style><section>""" + "".join(
        f'<label><input type=checkbox>{name}</label>' for name in names
    ) + "</section><footer>Fixed action bar · offline test</footer>"
    with webdriver.Chrome(service=service, options=opts) as driver:
        driver.get("data:text/html;charset=utf-8," + quote(html))
        box = driver.find_elements(By.TAG_NAME, "input")
        labels = driver.find_elements(By.TAG_NAME, "label")
        assert driver.execute_script("return document.elementFromPoint(120,410).tagName") == 'FOOTER'
        q = Question("Languages", "checkbox", box[0], names, list(zip(box, labels)))
        expected = [names[i] for i in (8, 11, 36)]
        assert q.write(expected) and q.current() == expected
        assert q.write(expected) and q.current() == expected
        assert q.write(expected[:2]) and q.current() == expected[:2]
        driver.save_screenshot(str(root/"long-options.png"))
        print("OK: 52 options, 3 selected, repeat, deselection, readback")


if __name__ == "__main__":
    main()
