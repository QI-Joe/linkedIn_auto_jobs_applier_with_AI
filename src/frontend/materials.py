"""本机选版和网页 CV 选项分开处理。网页文件同名不等于内容一致。"""
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4

from lxml.html import HtmlElement

from src.frontend.catalog import checked_detail
from src.panel.resumes import available_resumes, select_resume
from src.preparation.materials import digest
from src.utils.job import Job


CACHE = Path("data_folder/frontend/resumes")


def recommendation(site: str, row: dict, cache: Path = CACHE) -> dict:
    target = checked_detail(site, row)
    job = Job(row["title"], row["company"], row["location"], target, row.get("apply_method", "unknown"),
              platform=site, description=row["description"])
    profile = Path("env/plain_text_resume.yaml")
    files = available_resumes()
    assets = {name: digest(path) for name, path in files.items()}
    inputs = [site, row["id"], job.title, job.company, job.description, assets,
              digest(profile) if profile.is_file() else "", "selection-v1"]
    key = sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    # checked_detail 已校验职位编号格式，缓存不包含履历或正文。
    path = cache / f"{site}-{row['id']}.json"
    if path.is_file():
        record = json.loads(path.read_text(encoding="utf8"))
        if not isinstance(record, dict):
            raise ValueError("简历选版缓存格式无效")
        name = record.get("version")
        if (record.get("key") == key and isinstance(name, str) and name in assets
                and record.get("pdf") == assets[name]):
            return dict(version=name, cached=True, reason="已核对本机 PDF 与职位版本")
    name, reason = select_resume(job, "")
    if name not in assets or digest(files[name]) != assets[name]:
        raise ValueError("简历原件在选版期间发生变化")
    record = dict(version=name, key=key, pdf=assets[name])
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix("." + uuid4().hex + ".tmp")
    temp.write_text(json.dumps(record), encoding="utf8")
    temp.replace(path)
    return dict(version=name, cached=False, reason=reason)


def saved_resumes(root: HtmlElement) -> list[dict]:
    """仅在可选简历控件中寻找材料，不向面板传文件名、路径或账号。"""
    rows = []
    labels = {n.get("for"): n.text_content() for n in root.xpath("//label[@for]")}
    files = None
    for node in root.xpath("//input[@type='radio']|//option|//*[@role='radio' or @role='option']"):
        group = node.xpath("ancestor::*[self::label or self::fieldset or self::select or @role='radiogroup'][1]")
        hints = " ".join(el.get(key, "") for el in [node, *group]
                         for key in ("name", "class", "id", "aria-label", "data-testid"))
        text = labels.get(node.get("id"), "") + " " + node.text_content()
        if group and group[0].tag == "label":
            text += " " + group[0].text_content()
        if not re.search(r"resume|résumé|\bcv\b|履歷|簡歷|简历|\.(?:pdf|docx?)\b", hints+" "+text, re.I):
            continue
        if not text.strip() or re.search(r"upload|上載|上傳|上传|不附|without|no resume|choose (?:a |your )?", text, re.I):
            continue
        if files is None:
            files = available_resumes()
        matches = [key for key, path in files.items() if path.name.casefold() == text.strip().casefold()]
        selected = ("checked" in node.attrib or "selected" in node.attrib
                    or node.get("aria-checked") == "true" or node.get("aria-selected") == "true")
        rows.append(dict(version=matches[0] if len(matches) == 1 else "", selected=selected,
                         locator=node.getroottree().getpath(node)))
    return rows
