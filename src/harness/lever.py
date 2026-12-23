"""只读香港公开岗位，同时核对 Lever API 和该岗位公开页面的结构化正文。"""
from html import unescape
import json
import re

from lxml import html
import requests

from src.utils.job import Job


def parse(link: str, api: dict, page: bytes) -> Job:
    key = link.rsplit("/", 1)[-1]
    if api["id"] != key or api["hostedUrl"] != link:
        raise ValueError("Lever 职位身份不一致")
    location = api["categories"]["location"]
    if "hong kong" not in location.casefold():
        raise ValueError("无法确认香港工作地点")
    doc = html.fromstring(page)
    records = []
    for raw in doc.xpath('//script[@type="application/ld+json"]/text()'):
        obj = json.loads(raw)
        if isinstance(obj, dict) and obj.get("@type") == "JobPosting":
            records.append(obj)
    if len(records) != 1:
        raise ValueError("缺少唯一的 JobPosting 正文")
    row = records[0]
    title = " ".join(unescape(row["title"]).split())
    company = row["hiringOrganization"]["name"].strip()
    if title != " ".join(api["text"].split()) or not company:
        raise ValueError("职位标题或公司信息异常")
    # 仅用 descriptionPlain 会丢失部分公司的完整要求。保留结构化职责和 API 独有的段落。
    sections = [row["description"], api.get("descriptionPlain", "")]
    for part in api["lists"]:
        sections.extend([part["text"], part["content"]])
    sections.append(api.get("additionalPlain", ""))
    lines = []
    for index, section in enumerate(sections):
        if not section:
            continue
        if index in (1, len(sections) - 1):
            fragments = section.splitlines()
        else:
            fragments = html.fragment_fromstring(section, create_parent=True).itertext()
        previous = " ".join(lines)
        for line in fragments:
            clean = " ".join(line.split())
            if clean and (not index or clean not in previous):
                lines.append(clean)
    description = "\n".join(lines)
    if len(description) < 100:
        raise ValueError("职位正文过短")
    return Job(title, company, location, link, "External", "lever", description=description,
               platform_specific_data={"job_id": key})


def fetch(link: str) -> Job:
    match = re.fullmatch(r"https://jobs\.lever\.co/([A-Za-z0-9_-]+)/([0-9a-f-]{36})", link)
    if not match:
        raise ValueError("仅支持无查询参数的 Lever 公开职位链接")
    site, key = match.groups()
    api = requests.get(f"https://api.lever.co/v0/postings/{site}/{key}", timeout=20, allow_redirects=False)
    if api.status_code != 200:
        raise RuntimeError(f"Lever 职位接口 HTTP {api.status_code}")
    page = requests.get(link, timeout=20, allow_redirects=False)
    if page.status_code != 200:
        raise RuntimeError(f"公开职位详情 HTTP {page.status_code}")
    return parse(link, api.json(), page.content)
