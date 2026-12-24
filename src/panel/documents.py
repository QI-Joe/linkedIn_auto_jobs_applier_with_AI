"""面板只在专用空白标签中打印，避免调用桌面 Office 或系统打印对话框。"""
from base64 import b64decode
from html import escape
from pathlib import Path
import re
import shutil
from tempfile import mkdtemp
from unicodedata import normalize

from docx import Document
from pypdf import PdfReader
from selenium.webdriver.remote.webdriver import WebDriver
import yaml

from src.jobsdb.letter import base_letter
from src.panel.resumes import STYLES, resume_source
from src.preparation.attachments import letter_name, resume_name
from src.utils.strings import DOCUMENT_STYLE
from src.utils.coverLetter import CoverLetterPDF
from src.utils.job import Job


class LetterCheckError(ValueError):
    """只包含可显示的求职信校验信息。"""


def validate_letter(path: Path, job: Job) -> None:
    reader = PdfReader(path)
    if len(reader.pages) != 1:
        raise LetterCheckError("求职信页数不为一页")
    # Chrome 的 PDF 字形映射可把工、大提取成康熙部首。只做兼容等价和空白归一。
    def canonical(value: str) -> str:
        return " ".join(normalize("NFKC", value).split())

    text = canonical(reader.pages[0].extract_text())
    if "[[" in text or not job.title.strip() or canonical(job.title) not in text:
        raise LetterCheckError("求职信有未替换占位符或职位名称不符")
    if not job.company.strip() or canonical(job.company) not in text:
        raise LetterCheckError("求职信公司名称不符")


def letter_style(choice: str, title: str) -> str:
    if choice not in {"Software", "Chinese"}:
        for key, pattern in [("C", r"blockchain|web3|區塊鏈|区块链"),
                             ("D", r"data (?:engineer|platform|warehouse)|數據工程|数据工程"),
                             ("E", r"fintech|financial technology|金融科技")]:
            if re.search(pattern, title, re.I):
                return key
    return STYLES.get(choice, "A")


def paragraphs(op: CoverLetterPDF, style: str) -> list[str]:
    """使用本地模板及核对过的固定段落，不把简历发给模型改写。"""
    if style == "B":
        return [p.text for p in base_letter(op).paragraphs]
    ref = DOCUMENT_STYLE[style][1]
    doc = Document(op._resolve_cover_letter_template_path(ref))
    lines = [p.text for p in doc.paragraphs]
    if style == "F":
        if len(lines) != 13 or "JoJo Ventures" not in lines[4]:
            raise LetterCheckError("中文求职信模板需要复核")
        return [lines[1], "我希望申请贵司的[[job_title]]岗位。我在香港理工大学学习人工智能与大数据计算，并参与了语言模型和图神经网络研究。",
                lines[4], lines[6], lines[8], "感谢您审阅我的申请，期待有机会进一步介绍相关项目。"]
    if style in {"C", "D", "E"}:
        # 原 D 模板会把目标岗位名填成过去实习的职称，仅选用核实过的项目段落。
        focus = lines[3].split("My work as a research assistant")[0].strip().replace("explainable tools like Sharply", "model explanation techniques")
        if not focus or "[[" in focus:
            raise LetterCheckError("技术方向模板需要复核")
        result = paragraphs(op, "A")
        result[2] = focus
        return result
    if len(lines) != 7 or "For AI-Care," not in lines[3] or "JoJo Ventures" not in lines[4]:
        raise LetterCheckError("AI 求职信模板需要复核")
    return ["Dear [[company]] Hiring Team,",
            "I am applying for the [[job_title]] position at [[company]]. My work combines applied machine "
            "learning research at The Hong Kong Polytechnic University with the development of AI applications.",
            "I worked on language model fine-tuning and quantization for large-scale text analysis. "
            "I also implemented graph neural network baselines and evaluated them on time-series data.",
            "For AI-Care," + lines[3].split("For AI-Care,", 1)[1], lines[4],
            "Thank you for considering my application. I would welcome the opportunity to discuss how "
            "my research and engineering experience could contribute to your team."]


def render_letter(driver: WebDriver, op: CoverLetterPDF, job: Job, choice: str) -> None:
    lines = paragraphs(op, letter_style(choice, job.title))
    source = resume_source(choice, Path(op.input_docx_folder))
    profile = yaml.safe_load(Path("env/plain_text_resume.yaml").read_text(encoding="utf8"))["personal_information"]
    name = escape(f'{profile["name"]} {profile["surname"]}'.strip())
    email = escape(profile["email"].strip())
    if not name or "@" not in email:
        raise ValueError("求职信缺少联系信息")
    body = []
    for paragraph in lines:
        text = paragraph.replace("[[company]]", job.company).replace("[[job_title]]", job.title)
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
    closing = "此致，敬礼" if choice == "Chinese" else "Yours sincerely,"
    markup += f"<p>{closing}<br>{name}</p>"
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
    staged = folder / resume_name(source)
    shutil.copyfile(source, staged)
    op.resume_path = str(staged)
    op.pdf = folder / letter_name(job.company)
    op.pdf.write_bytes(b64decode(pdf["data"]))
    validate_letter(op.pdf, job)


def letter_pdf(job: Job, text: str, path: Path) -> None:
    """只排版已复核的英文文本。逐字回读，防止漏段、乱码和分页。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import simpleSplit

    width, height = A4
    name = text.splitlines()[-1].strip()
    if not name or not text.startswith("Dear Hiring Manager,") or not text.endswith("Yours sincerely,\n" + name):
        raise LetterCheckError("求职信称呼或落款未核实")
    page = Canvas(str(path), pagesize=A4, invariant=1)
    page.setTitle("Cover Letter - " + job.company)
    page.setAuthor(name)
    page.setFillColorRGB(.08, .19, .29)
    page.setFont("Helvetica-Bold", 19)
    page.drawString(62, height - 80, name)
    page.setStrokeColorRGB(.12, .39, .46)
    page.line(62, height - 96, width - 62, height - 96)
    page.setFont("Helvetica", 11.5)
    y = height - 136
    for paragraph in text.split("\n\n"):
        for line in simpleSplit(paragraph, "Helvetica", 11.5, width - 124):
            if y < 60 or page.stringWidth(line, "Helvetica", 11.5) > width - 124:
                raise LetterCheckError("求职信超出一页或版心")
            page.drawString(62, y, line)
            y -= 18
        y -= 12
    page.save()
    validate_letter(path, job)
    actual = PdfReader(path).pages[0].extract_text()
    if " ".join(actual.split()) != " ".join((name + " " + text).split()):
        raise LetterCheckError("求职信 PDF 和核准正文不一致")
