"""在上游 Python 环境内复用事实核对与 Chromium 打印，输入输出均走标准流。"""
import asyncio
from base64 import b64encode
import json
from pathlib import Path
import re
import sys


async def letter_pdf(resume_id: str, horizontal: int) -> str:
    from app.pdf import PRINT_ERROR_SELECTOR, close_pdf_renderer, render_resume_pdf

    if not re.fullmatch(r"[a-zA-Z0-9_-]+", resume_id) or horizontal not in range(0, 16):
        raise ValueError("打印参数无效")
    url = f"http://127.0.0.1:3000/print/cover-letter/{resume_id}?pageSize=A4"
    # 模板自身已有 25 mm 内边距。避免 HTTP 默认再附加 10 mm 挤掉署名。
    margins = dict(top=0, bottom=0, left=horizontal, right=horizontal)
    try:
        pdf = await render_resume_pdf(url, "A4", f".cover-letter-print, {PRINT_ERROR_SELECTOR}", margins)
        return b64encode(pdf).decode("ascii")
    finally:
        await close_pdf_renderer()


def main() -> None:
    sys.path.insert(0, str(Path.cwd()))
    from app.services.writing_quality import fact_violations

    data = json.load(sys.stdin)
    if "resume_id" in data:
        print(json.dumps(dict(pdf=asyncio.run(letter_pdf(**data)))))
        return
    issues = {}
    for row in data["rows"]:
        violations = fact_violations(row["before"], row["after"])
        if violations:
            issues[row["id"]] = violations
    print(json.dumps(issues))


if __name__ == "__main__":
    main()
