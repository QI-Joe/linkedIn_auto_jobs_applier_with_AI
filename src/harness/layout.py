"""直接测量交付 PDF 的文字位置。所有坐标先转成毫米，预览仅写入本地。"""
from pathlib import Path
import re
from unicodedata import normalize

import pypdfium2 as pdfium

MM = 25.4 / 72


def compact(text: str) -> str:
    return re.sub(r"[\W_]+", "", normalize("NFKC", text).casefold())


def inspect_pdf(path: Path, expected: int, margin: float, *, required: tuple[str, ...] = (),
                previews: bool = True) -> dict:
    if expected not in (1, 2) or not 5 <= margin <= 30:
        raise ValueError("页数或页边距无效")
    pages = []
    issues = []
    text = []
    with pdfium.PdfDocument(path) as doc:
        if len(doc) != expected:
            issues.append("page_count")
        for index, page in enumerate(doc, start=1):
            width, height = page.get_size()
            layer = page.get_textpage()
            value = layer.get_text_bounded()
            text.append(value)
            if previews:
                bitmap = page.render(scale=1.5)
                bitmap.to_pil().save(path.with_name(f"{path.stem}-{index}.png"))
                bitmap.close()
            spans = []
            outside = False
            for i in range(layer.count_rects()):
                left, bottom, right, top = layer.get_rect(i)
                if right <= left or top <= bottom:
                    continue
                if left < -1 or right > width + 1 or bottom < -1 or top > height + 1:
                    outside = True
                # 排除页码等最下方短标记，避免短正文靠页脚虚假达标。
                if top * MM < 12 and (right-left) * MM < 30:
                    continue
                # Resume Matcher 在续页的右上角打印姓名与页码。它们位于正文边距之外。
                if index > 1 and (height-bottom)*MM < margin and left > width*0.65:
                    continue
                spans.append(((height-top)*MM, (height-bottom)*MM))
            layer.close()
            page.close()
            spans.sort()
            start, end = spans[0] if spans else (0, 0)
            gap = 0.0
            for y0, y1 in spans:
                gap = max(gap, y0 - end)
                end = max(end, y1)
            bottom_mm = height*MM - end
            fill = (end-start) / (height*MM-2*margin)
            flags = []
            if len(compact(value)) < 150 or "[[" in value or "\ufffd" in value:
                flags.append("text")
            if outside or min(start, bottom_mm) < margin-3:
                flags.append("overflow")
            if fill < (0.93 if expected == 2 else 0.90):
                flags.append("underfilled")
            if gap > 22 or start > margin + 12:
                flags.append("large_gap")
            pages.append(dict(number=index, fill=round(fill, 3), top_mm=round(start, 1),
                              bottom_mm=round(bottom_mm, 1), gap_mm=round(gap, 1),
                              chars=len(value), flags=flags))
            issues.extend(f"{index}:{flag}" for flag in flags)
    extracted = compact(" ".join(text))
    if any(not compact(part) or compact(part) not in extracted for part in required):
        issues.append("missing_text")
    return dict(pages=pages, issues=issues, passed=not issues)
