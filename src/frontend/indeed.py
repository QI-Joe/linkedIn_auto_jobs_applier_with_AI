"""香港 Indeed 的只读页面适配器。链接供查看，解析过程不访问网络或触发表单。"""
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from lxml.html import HtmlElement


ORIGIN = "https://hk.indeed.com"
HOSTS = {"hk.indeed.com", "secure.indeed.com", "smartapply.indeed.com"}
JOB_KEY = re.compile(r"[0-9a-fA-F]{16}")
HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)


def accepts(url: str) -> bool:
    if not isinstance(url, str) or re.search(r"[\s\x00-\x20\x7f\\]", url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc.lower() in HOSTS


def search_url(keyword: str, page: int = 1) -> str:
    if not isinstance(keyword, str) or not keyword.strip():
        raise ValueError("Indeed 搜索关键词不能为空")
    if type(page) is not int or page < 1:
        raise ValueError("Indeed 页码须为正整数")
    params = {"q": keyword.strip(), "l": "Hong Kong"}
    # 手动跳页的传统偏移量。已打开页面的下一页以站点链接为准。
    if page > 1:
        params["start"] = str((page - 1) * 10)
    return ORIGIN + "/jobs?" + urlencode(params)


def _visible(node: HtmlElement) -> bool:
    for item in [node, *node.iterancestors()]:
        if (item.get("data-probe-hidden") == "true" or item.get("aria-hidden") == "true"
                or "hidden" in item.attrib or HIDDEN.search(item.get("style", ""))):
            return False
    return True


def _text(node: HtmlElement) -> str:
    text = node.xpath(".//text()[not(ancestor::script or ancestor::style or ancestor::template)]")
    return " ".join(" ".join(text).split())


def _first(node: HtmlElement, xpath: str) -> str:
    for item in node.xpath(xpath):
        value = _text(item)
        if value and _visible(item):
            return value
    return ""


def _key(url: str, name: str) -> str:
    values = parse_qs(urlsplit(url).query, keep_blank_values=True).get(name, [])
    return values[0] if len(values) == 1 and JOB_KEY.fullmatch(values[0]) else ""


def _canonical(key: str) -> str:
    # 不保存广告跳转参数、行为追踪标识或申请 session。
    return ORIGIN + "/viewjob?jk=" + key


def _local_link(url: str, href: str) -> str:
    try:
        target = urljoin(url, href)
    except ValueError:
        return ""
    if accepts(target) and urlsplit(target).hostname == "hk.indeed.com":
        return target
    return ""


def _cards(root: HtmlElement, url: str) -> list[dict]:
    jobs = {}
    anchors = root.xpath(
        ".//a[@data-jk or starts-with(@id,'job_') or contains(@href,'jk=')"
        " or contains(@class,'jcs-JobTitle')]"
    )
    for link in anchors:
        href = _local_link(url, link.get("href", ""))
        if not href or not _visible(link):
            continue
        key = link.get("data-jk") or link.get("id", "").removeprefix("job_")
        linked = (_key(href, "jk") or _key(href, "vjk")) if link.get("href") else ""
        if not JOB_KEY.fullmatch(key):
            key = linked
        if not key or key in jobs or (linked and linked != key):
            continue
        title = _first(link, ".//span[@title or starts-with(@id,'jobTitle-')]") or _text(link)
        if not title:
            continue
        containers = link.xpath(
            "ancestor::*[contains(@class,'job_seen_beacon') or @data-testid='job-card'"
            " or contains(@class,'jobsearch-SerpJobCard') or self::article or self::li][1]"
        )
        # 忽略页脚、返回列表链接和详情栏里无职位卡片的推荐跳转。
        if not containers and not (link.get("data-jk") or link.xpath("ancestor::h2|ancestor::h3")):
            continue
        card = containers[0] if containers else link
        jobs[key] = dict(
            id=key, title=title, url=_canonical(key),
            company=_first(card, ".//*[@data-testid='company-name' or contains(@class,'companyName')]"),
            location=_first(card, ".//*[@data-testid='text-location' or contains(@class,'companyLocation')]"),
            description=_first(card, ".//*[@data-testid='jobsnippet_footer' or contains(@class,'job-snippet')]"),
            posted=_first(card, ".//*[@data-testid='myJobsStateDate' or @data-testid='job-age']"),
        )
    return list(jobs.values())


def _next(root: HtmlElement, url: str) -> str:
    links = root.xpath(
        ".//a[@data-testid='pagination-page-next' or @rel='next' or @aria-label='Next Page'"
        " or @aria-label='Next' or @aria-label='下一頁' or @aria-label='下一页']"
    )
    for link in links:
        if not _visible(link) or link.get("aria-disabled") == "true":
            continue
        target = _local_link(url, link.get("href", ""))
        if not target:
            continue
        parts = urlsplit(target)
        if parts.hostname != "hk.indeed.com" or parts.path.rstrip("/") != "/jobs":
            continue
        before = parse_qs(urlsplit(url).query)
        after = parse_qs(parts.query)
        if any(k in before and before[k] != after.get(k) for k in ("q", "l")):
            continue
        offsets = after.get("start", [])
        current = before.get("start", ["0"])[0]
        if (len(offsets) == 1 and re.fullmatch("[0-9]{1,8}", offsets[0])
                and re.fullmatch("[0-9]{1,8}", current) and int(offsets[0]) > int(current)):
            return target
    return ""


def _detail(root: HtmlElement, key: str) -> dict:
    return dict(
        id=key, url=_canonical(key),
        title=_first(root, ".//*[contains(@class,'jobsearch-JobInfoHeader-title')"
                     " or @data-testid='jobsearch-JobInfoHeader-title']") or _first(root, ".//h1"),
        company=_first(root, ".//*[@data-testid='inlineHeader-companyName'"
                       " or @data-testid='jobsearch-CompanyInfoContainer']//a")
        or _first(root, ".//*[@data-testid='inlineHeader-companyName']"),
        location=_first(root, ".//*[@data-testid='inlineHeader-companyLocation'"
                        " or @data-testid='job-location' or @id='jobLocationText']"),
        description=_first(root, ".//*[@id='jobDescriptionText' or @data-testid='job-description']"),
    )


def _apply_method(root: HtmlElement) -> str:
    for control in root.xpath(".//button|.//a|.//*[@role='button']"):
        if not _visible(control):
            continue
        label = (_text(control) or control.get("aria-label", "")).casefold()
        if (control.get("id") == "applyButtonLinkContainer"
                or re.search(r"apply on (?:the )?company (?:web)?site|到公司網站申請|在公司網站申請", label)):
            return "external"
        if control.get("id") == "indeedApplyButton" or label in {"apply now", "立即申請", "立即申请"}:
            return "indeed"
    return "unknown"


def parse_page(root: HtmlElement, url: str) -> dict:
    """识别当前用户可见的页面。只在能核对职位编号时才关联详情。"""
    result = dict(stage="unknown", jobs=[], next_url="")
    if not accepts(url):
        return result
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    headings = " ".join(_text(n) for n in root.xpath(".//title|.//h1|.//h2|.//*[@role='alert']")
                        if n.tag == "title" or _visible(n))
    if (re.search(r"blocked - indeed|just a moment|additional verification|verify (?:you are|you're)"
                  r" (?:a )?human|security check|安全驗證|人機驗證", headings, re.I)
            or root.xpath(".//*[@id='challenge-form' or @id='cf-challenge-running']")):
        result["stage"] = "blocked"
    elif (parts.hostname == "secure.indeed.com" or path.startswith(("/account/login", "/auth"))
          or any(_visible(field) for field in root.xpath(".//input[@type='password']"))):
        result["stage"] = "login"
    elif (parts.hostname == "smartapply.indeed.com" or path == "/apply" or path.startswith(("/apply/", "/applystart"))
          or any(_visible(item) for item in root.xpath(".//*[@id='ia-container' or @data-testid='indeed-apply-form']"))):
        submit = " ".join(_text(item) for item in root.xpath(".//button") if _visible(item))
        review = re.search(r"review (?:your )?application|submit (?:your )?application|提交申請|檢查申請",
                           headings + " " + submit, re.I)
        result["stage"] = "review" if review or path.endswith("/review") else "apply"
    elif path == "/viewjob":
        if re.search(r"job has expired|job (?:is )?no longer available|職位已過期|職位已截止",
                     headings + " " + _first(root, ".//*[contains(@class,'expired')]"), re.I):
            result["stage"] = "expired"
            return result
        key = _key(url, "jk")
        if key:
            job = _detail(root, key)
            if job["title"] and job["description"]:
                job["apply_method"] = _apply_method(root)
                result.update(stage="detail", jobs=[job])
    elif path == "/jobs" or path.endswith(("-jobs.html", "-jobs")):
        jobs = _cards(root, url)
        result.update(stage="search", jobs=jobs, next_url=_next(root, url))
        selected = _key(url, "vjk")
        for job in jobs:
            if job["id"] != selected:
                continue
            # 搜索页右栏可能在换卡后延迟渲染。标题不符时不拼接详情。
            detail = _detail(root, selected)
            if (detail["title"] == job["title"] and detail["description"]
                    and job["company"] and job["company"] == detail["company"]):
                job["description"] = detail["description"]
                job["apply_method"] = _apply_method(root)
            break
    return result
