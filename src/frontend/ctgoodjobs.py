"""CTgoodjobs 香港站。只解析已取得的页面，不点击 Apply Now 或发送表单。"""
import json
import re
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from lxml import html
from lxml.html import HtmlElement


HOST = "jobs.ctgoodjobs.hk"
APPLY_HOST = "www.ctgoodjobs.hk"
APPLY_PATH = "/ctjob/apply/jobapply.asp"
JOB = re.compile(r"/job/([0-9]+)(?:/[^/]+)?/?$")
HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)


def accepts(url: str) -> bool:
    """只接受香港职位站及已识别的站内申请路径。"""
    if not isinstance(url, str) or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    if parts.netloc.lower() == APPLY_HOST:
        return parts.path.lower() == APPLY_PATH
    return parts.netloc.lower() == HOST


def search_url(keyword: str, page: int = 1) -> str:
    """生成公开职位关键词路径。翻页时优先采用页面实际提供的下一页链接。"""
    if type(page) is not int or page < 1:
        raise ValueError("CTgoodjobs 页码必须为正整数")
    if not isinstance(keyword, str) or not re.search(r"[^\W_]", keyword):
        raise ValueError("CTgoodjobs 搜索词不能为空")
    slug = quote("-".join(keyword.lower().split()), safe="")
    url = f"https://{HOST}/jobs/{slug}-jobs"
    return url if page == 1 else f"{url}?page={page}"


def _visible(node: HtmlElement) -> bool:
    for current in [node, *node.iterancestors()]:
        if ("hidden" in current.attrib or current.get("data-probe-hidden") == "true"
                or current.get("aria-hidden") == "true" or HIDDEN.search(current.get("style", ""))):
            return False
    return True


def _text(root: HtmlElement) -> str:
    words = root.xpath(".//text()[not(ancestor::script or ancestor::style or ancestor::template)]")
    return " ".join(" ".join(words).split())


def _first(root: HtmlElement, xpath: str) -> str:
    for node in root.xpath(xpath):
        value = _text(node)
        if value and _visible(node):
            return value
    return ""


def _attribute(root: HtmlElement, name: str, classes: str) -> str:
    for node in root.xpath(".//*[@itemprop or @class]"):
        tokens = node.get("class", "").lower().split()
        if node.get("itemprop") == name or any(token in classes.split() for token in tokens):
            value = _text(node)
            if value and _visible(node):
                return value
    return ""


def _resolve(url: str, href: str) -> str:
    try:
        absolute = urljoin(url, href)
    except ValueError:
        return ""
    return absolute if accepts(absolute) else ""


def _card(link: HtmlElement) -> HtmlElement:
    """只取当前卡片，避免读到下一家公司的资料。"""
    for parent in link.iterancestors():
        if parent.tag in ("article", "li") or parent.get("data-job-id") or re.search(
                r"\b(?:job[-_]?card|job[-_]?item|job[-_]?result|job[-_]?box)\b", parent.get("class", ""), re.I):
            return parent
    return link


def _cards(root: HtmlElement, url: str) -> list[dict]:
    rows = {}
    # 桌面版还有右栏的 New Tab 和推荐职位，仅取左侧列表的 .jc-position。
    listing = root.xpath("descendant-or-self::*[@id='job-list-pv']")
    if listing:
        links = listing[0].xpath(".//a[@href and contains(@class, 'jc-position')]")
    else:
        links = root.xpath(".//article//a[@href] | .//li//a[@href] | .//a[@href and contains(@class,'jc-position')]")
    for link in links:
        target = _resolve(url, link.get("href"))
        match = JOB.fullmatch(urlsplit(target).path)
        if not match or not _visible(link):
            continue
        job_id = match[1]
        title = _text(link) or link.get("title") or link.get("aria-label")
        if not title or job_id in rows or title.lower() in {"apply now", "save", "立即申請", "收藏"}:
            continue
        card = _card(link)
        company = _attribute(card, "hiringOrganization", "jc-company company company-name companyname")
        if not company and listing:
            company = _first(card, ".//a[contains(@href,'/company/') or contains(@class,'jc-company')]")
        info = ".//div[contains(@class,'jc-info')]/div"
        location = _first(card, info + "[contains(@class,'col-12')]")
        posted = _first(card, ".//div[contains(@class,'jc-other')]/div")
        fields = card.xpath(info + "[contains(@class,'col-6')]")
        # 栏位不全时，单凭顺序无法知道是年限还是薪资。
        experience, salary = "", ""
        if len(fields) == 2:
            experience, salary = _text(fields[0]), _text(fields[1])
        highlights = card.xpath(".//div[contains(@class,'jc-highlight')]/ul/li")
        rows[job_id] = dict(
            id=job_id, title=title, url=target.split("?")[0].split("#")[0], company=company,
            description="", highlights=[_text(item) for item in highlights if _visible(item)],
            experience=experience, salary=salary,
            location=location or _attribute(card, "jobLocation", "jc-location location job-location district"),
            posted=posted or _attribute(card, "datePosted", "jc-date posted-date"))
    for panel in root.xpath(".//*[@id='jd-content']"):
        if _visible(panel):
            _merge_panel(panel, rows, url)
    return list(rows.values())


def _method(root: HtmlElement, job_id: str, url: str) -> str:
    """只报告入口类别，不输出可执行的申请链接。"""
    method = "unknown"
    for link in root.xpath(".//a[contains(@class,'act-apply') or contains(@class,'btn--apply')]"):
        if not _visible(link):
            continue
        href = link.get("href", "")
        target = urlsplit(_resolve(url, href))
        if target.hostname == APPLY_HOST:
            if parse_qs(target.query, keep_blank_values=True).get("m_jobid") != [job_id]:
                return "mismatch"
            method = "ctgoodjobs"
        elif not target.hostname and href.startswith("https://"):
            method = "external"
        elif method == "unknown":
            method = "entry"
    return method


def _description(root: HtmlElement) -> str:
    # 外层容器还包含分享、申请及相似职位等控件，仅采集职位正文。
    section = ".//*[@id='jd__desc']"
    return (_first(root, section + "/div[contains(@class,'jd__desc')]")
            or _first(root, section + "[not(./*)]"))


def _merge_panel(panel: HtmlElement, rows: dict, url: str) -> None:
    # 切卡时右栏可能尚未加载完成，New Tab 链接、标题及申请职位编号不得冲突。
    title = _first(panel, ".//h2[contains(@class, 'jd__job-title')]") or _first(panel, ".//h2")
    company = _first(panel, ".//a[contains(@class,'jd__comp')]")
    description = _description(panel)
    if not title or not description:
        return
    for link in panel.xpath(".//a[@href and contains(@class, 'action-btn')]"):
        match = JOB.fullmatch(urlsplit(_resolve(url, link.get("href"))).path)
        if not match or match[1] not in rows:
            continue
        row = rows[match[1]]
        if company and row["company"] and company != row["company"]:
            return
        method = _method(panel, match[1], url)
        if title == row["title"] and method != "mismatch":
            row.update(description=description, apply_method=method, company=company or row["company"])
        return


def _next(root: HtmlElement, url: str) -> str:
    # 不从职位总数猜测分页。只使用同一搜索页的明确翻页链接。
    source = urlsplit(url)
    params = parse_qs(source.query, keep_blank_values=True)
    labels = {"next", "next page", "go to next page", "下一頁", "下一页", "›", ">"}
    for node in root.xpath(".//a[@href] | .//link[@rel='next'][@href]"):
        label = (node.get("aria-label") or _text(node)).strip().lower()
        if node.get("rel") != "next" and label not in labels:
            continue
        if not _visible(node) or node.get("aria-disabled") == "true":
            continue
        target = _resolve(url, node.get("href"))
        dest = urlsplit(target)
        if dest.path != source.path:
            continue
        query = parse_qs(dest.query, keep_blank_values=True)
        before, after = params.get("page", ["1"]), query.get("page", [])
        if (len(before) == len(after) == 1 and re.fullmatch(r"[0-9]{1,6}", before[0])
                and re.fullmatch(r"[0-9]{1,6}", after[0]) and int(after[0]) == int(before[0]) + 1
                and dict(params, page=after) == query):
            return target
    return ""


def _posting(root: HtmlElement, url: str, job_id: str) -> dict:
    # 搜索结果与推荐职位可能也有结构化数据，不能当作当前详情。
    anonymous = []
    for script in root.xpath(".//script[@type='application/ld+json']"):
        try:
            data = json.loads(script.text or "")
        except json.JSONDecodeError:
            continue
        entries = data if isinstance(data, list) else [data]
        if isinstance(data, dict) and isinstance(data.get("@graph"), list):
            entries = data["@graph"]
        for row in entries:
            if not isinstance(row, dict) or row.get("@type") != "JobPosting":
                continue
            target = row.get("url")
            if not target:
                anonymous.append(row)
            elif isinstance(target, str):
                match = JOB.fullmatch(urlsplit(_resolve(url, target)).path)
                if match and match[1] == job_id:
                    return row
    return anonymous[0] if len(anonymous) == 1 else {}


def _string(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _detail(root: HtmlElement, url: str, job_id: str) -> list[dict]:
    row = _posting(root, url, job_id)
    title = (_first(root, ".//*[contains(@class,'jd__job-title')]")
             or _first(root, ".//h1") or _string(row.get("title")))
    if not title:
        return []
    if _string(row.get("title")) and _string(row["title"]).casefold() != title.casefold():
        # 旧卡片的 JSON-LD 不得补充当前岗位信息。
        row = {}
    org = row.get("hiringOrganization")
    company = _string(org.get("name")) if isinstance(org, dict) else ""
    location = row.get("jobLocation")
    if isinstance(location, list):
        location = location[0] if location else {}
    address = location.get("address") if isinstance(location, dict) else None
    locality = _string(address.get("addressLocality")) if isinstance(address, dict) else ""
    description = _description(root)
    if not description:
        description = _attribute(root, "description", "job-description job-desc job-detail-content jobdescription")
    if not description and _string(row.get("description")):
        description = _text(html.fragment_fromstring(row["description"], create_parent="div"))
    method = _method(root, job_id, url)
    if method == "mismatch":
        return []
    return [dict(id=job_id, title=title, description=description, apply_method=method,
                 posted=_string(row.get("datePosted")),
                 url=url.split("?")[0].split("#")[0],
                 company=company or _attribute(root, "hiringOrganization", "jd__comp company company-name companyname"),
                 location=locality or _attribute(root, "jobLocation", "location job-location district"))]


def parse_page(root: HtmlElement, url: str) -> dict:
    """只根据页面证据识别状态。提醒订阅也带登录框，不能见到密码框就当作登录页。"""
    result = dict(stage="unknown", jobs=[], next_url="")
    if not accepts(url):
        return result
    path = urlsplit(url).path
    match = JOB.fullmatch(path)
    title = _first(root, ".//title").lower()
    heading = _first(root, ".//h1").lower()
    # 中文验证页可能没有 challenge-form，不能把它误判成搜索结果加载中。
    verification = (title.startswith(("请稍候", "請稍候", "請稍等")) and
                    re.search(r"安全[验驗][证證]|cloudflare", _text(root), re.I))
    if (verification or "just a moment" in title or "access denied" in title or "verify you are human" in heading
            or root.xpath(".//*[@id='challenge-form' or @id='cf-challenge-running']")):
        result["stage"] = "blocked"
    elif re.search(r"(?:job|position).*(?:expired|no longer available)|職位已(?:過期|失效)", heading):
        result["stage"] = "expired"
    elif (path.lower() == APPLY_PATH and any(_visible(n) for n in root.xpath(".//input[@type='password']"))):
        result["stage"] = "login"
    elif re.search(r"/(?:login|sign-in)(?:/|$)", path) or any(
            _visible(field) for field in root.xpath(
                ".//*[@role='dialog' or self::dialog]//input[@type='password']")):
        result["stage"] = "login"
    elif re.search(r"review (?:your )?application|核對申請|檢閱申請", heading):
        result["stage"] = "review"
    elif (re.search(r"/(?:apply|application)(?:/|$)", path) or any(
            _visible(field) for field in root.xpath(".//form//input[@type='file']"))):
        result["stage"] = "apply"
    elif match:
        jobs = _detail(root, url, match[1])
        if jobs:
            result.update(stage="detail", jobs=jobs)
    elif path.startswith("/jobs/") or path.rstrip("/") == "/jobs":
        result.update(stage="search", jobs=_cards(root, url), next_url=_next(root, url))
    return result
