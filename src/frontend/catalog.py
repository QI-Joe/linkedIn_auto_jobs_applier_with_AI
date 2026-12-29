"""关键词队列和页面导航边界。"""
import re
from urllib.parse import urlsplit

from lxml import html
from lxml.html import HtmlElement

from src.frontend import ctgoodjobs, indeed


SITES = {"indeed": indeed, "ctgoodjobs": ctgoodjobs}
GROUPS = {
    "AI 应用": ["AI Engineer", "AI Application Engineer", "Generative AI", "LLM Engineer", "AI Agent", "RAG"],
    "机器学习": ["Machine Learning Engineer", "Computer Vision", "NLP Engineer", "人工智能", "機器學習工程師"],
    "软件与后端": ["Python Developer", "Backend Developer", "Software Engineer", "Full Stack Developer"],
    "香港常用职称": ["Analyst Programmer", "Programmer", "Graduate Engineer", "Junior Developer", "程式編寫員"],
    "金融与数据": ["FinTech Developer", "Quantitative Developer", "Data Engineer", "Python"],
}


def search_plan(site: str, terms: list[str]) -> list[dict]:
    if not isinstance(site, str) or site not in SITES:
        raise ValueError("请选择 Indeed 或 CTgoodjobs")
    if not isinstance(terms, list) or not 1 <= len(terms) <= 30:
        raise ValueError("请提供 1 至 30 个关键词")
    rows = {}
    for raw in terms:
        if not isinstance(raw, str) or re.search(r"[\x00-\x1f]", raw):
            raise ValueError("每行只能填写一个关键词")
        term = " ".join(raw.split())
        if len(term) > 80 or not re.search(r"[^\W_]", term) or "/" in term or "\\" in term:
            raise ValueError("关键词应包含文字或数字，最多 80 字，不接受路径")
        rows.setdefault(term.casefold(), dict(keyword=term, url=SITES[site].search_url(term)))
    return list(rows.values())


def parse(site: str, url: str, markup: str) -> tuple[dict, HtmlElement]:
    if site not in SITES or not SITES[site].accepts(url):
        raise ValueError("页面已离开当前站点，停止读取")
    if not markup.strip():
        raise ValueError("页面内容为空")
    root = html.document_fromstring(markup, parser=html.HTMLParser(no_network=True))
    page = SITES[site].parse_page(root, url)
    if page["stage"] == "search" and not page["jobs"]:
        text = " ".join(root.xpath("//body//text()[not(ancestor::script or ancestor::style)]"))
        empty = re.search(r"no (?:matching )?(?:jobs|results)(?: found| match| for)|\b0 jobs found|"
                          r"沒有符合|搵唔到|找不到符合|未找到符合", text, re.I)
        page["stage"] = "empty" if empty else "unknown"
    return page, root


def checked_detail(site: str, job: dict) -> str:
    # 详情只能取自刚解析的卡片，不接收由浏览器传来的任意 URL。
    target = job["url"]
    parts = urlsplit(target)
    if site == "ctgoodjobs":
        match = ctgoodjobs.JOB.fullmatch(parts.path)
        if (ctgoodjobs.accepts(target) and parts.hostname == ctgoodjobs.HOST and match
                and match[1] == job["id"] and not parts.query and not parts.fragment
                and not re.search(r"(?:%2[ef]|%5c|/\.\.?/?$)", parts.path, re.I)):
            return target
    elif (site == "indeed" and indeed.JOB_KEY.fullmatch(job["id"])
          and target == indeed.ORIGIN + "/viewjob?jk=" + job["id"]):
        return target
    raise ValueError("详情地址与职位编号不一致")
