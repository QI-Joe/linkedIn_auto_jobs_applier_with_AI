"""面板只在专用空白标签中打印，避免调用桌面 Office 或系统打印对话框。"""
from base64 import b64decode
from html import escape
from pathlib import Path
from tempfile import mkdtemp

from pypdf import PdfReader
from selenium.webdriver.remote.webdriver import WebDriver
import yaml

from src.jobsdb.letter import base_letter
from src.preparation.materials import check_resume
from src.utils.coverLetter import CoverLetterPDF
from src.utils.job import Job


def render_letter(driver: WebDriver, op: CoverLetterPDF, job: Job) -> None:
    doc = base_letter(op)
    check_resume(Path(op.resume_path))
    profile = yaml.safe_load(Path("env/plain_text_resume.yaml").read_text(encoding="utf8"))["personal_information"]
    name = escape(f'{profile["name"]} {profile["surname"]}'.strip())
    email = escape(profile["email"].strip())
    if not name or "@" not in email:
        raise ValueError("求职信缺少联系信息")
    body = []
    for paragraph in doc.paragraphs:
        text = paragraph.text.replace("[[company]]", job.company).replace("[[job_title]]", job.title)
        if text.strip():
            body.append("<p>" + escape(text) + "</p>")
    markup = """<!doctype html><meta charset="utf-8"><style>
      @page {size:A4;margin:21mm 22mm}
      body{font:11pt/1.46 Arial,sans-serif;color:#192b3c}
      header{border-bottom:1px solid #b4c2d1;padding-bottom:12pt;margin-bottom:22pt}
      b{font-size:18pt} small{float:right;font-size:10pt;line-height:26pt}
      p{margin:0 0 11pt}
    </style>"""
    markup += f"<header><small>{email}</small><b>{name}</b></header>" + "".join(body)
    markup += f"<p>Yours sincerely,<br>{name}</p>"
    home = driver.current_window_handle
    driver.switch_to.new_window("tab")
    try:
        if driver.current_url != "about:blank":
            raise ValueError("打印标签页非空")
        driver.execute_script("document.open();document.write(arguments[0]);document.close()", markup)
        pdf = driver.execute_cdp_cmd("Page.printToPDF", {"preferCSSPageSize": True, "displayHeaderFooter": False})
    finally:
        driver.close()
        driver.switch_to.window(home)
    root = Path(op.out_dir).resolve()
    root.mkdir(exist_ok=True, parents=True)
    folder = Path(mkdtemp(dir=root, prefix="job-"))
    op.pdf = folder / f"Cover Letter-{folder.name[4:]}.pdf"
    op.pdf.write_bytes(b64decode(pdf["data"]))
    reader = PdfReader(op.pdf)
    text = " ".join(reader.pages[0].extract_text().split())
    if len(reader.pages) != 1 or "[[" in text or job.title not in text or job.company not in text:
        raise ValueError("求职信版面或信息未通过校验")
