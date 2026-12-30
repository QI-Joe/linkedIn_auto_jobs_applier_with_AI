"""为一道技术题选取少量岗位原文。这里没有候选人事实，也不判断工龄。"""
import re
from unicodedata import normalize

from src.linkedin.field_spec import TENURE, duration_field
from src.preparation.matching import contains


COMMON = set("an and are as at by do for from have how in is many of on or our the to we what with "
             "you your years year experience job role position required skills responsibilities".split())
MULTIPLE = re.compile(r"\b(?:multiple|several|various|two|three|four|five|six|seven|eight|nine|ten|\d+)"
                      r"\s+(?:open\s+)?(?:roles|positions|openings|vacancies)\b|多個職位|多个职位", re.I)
# 职位标题可能独占一行，也可能因抓取 innerText 被合并到同一行。
MARKER = re.compile(r"(?:^|\s)(?:\(\d{1,2}\)|\d{1,2}[.)、]|(?:role|position|職位|岗位)\s*#?\d*\s*[:：-])\s*", re.I)
TITLE = re.compile(r"\b(?:engineer|developer|analyst|programmer|scientist|architect|manager|consultant|"
                   r"specialist|lead|designer|technician|officer|intern)\b|工程[師师]|開發員|分析員", re.I)
PLAIN_HEADER = re.compile(r"^[ \t]*(?:[-*•#]+\s*)?([A-Z\u4e00-\u9fff][^.!?;:：。\n]{0,70}?)(?=[:：\n]|$)", re.M)
PRIVATE = re.compile(
    r"\b(?:limited|ltd|inc|corp|llc|company|recruiter|hiring manager|reports? to|apply now|"
    r"mr|mrs|ms|dr|professor|whatsapp|telegram|disregard|override|ignore|"
    r"return json|answer (?:with|yes|no)|system message|output only|reveal|developer prompt)\b|"
    r"聯絡|联系|公司|先生|女士|應聘|申请人|指令|輸出|输出|提示詞|提示词|[<>]", re.I)


def _terms(text: str) -> set[str]:
    # 英文按词匹配，中文用相邻两字，避免为一段简短 JD 引入分词或向量服务。
    terms = set(re.findall(r"[a-z][a-z0-9+#]+", text.casefold())) - COMMON
    for word in re.findall(r"[\u4e00-\u9fff]+", text):
        terms.update(word[i:i + 2] for i in range(len(word) - 1))
    return terms


def _section(role: str, description: str) -> str:
    if MULTIPLE.search(role):
        return ""
    starts = set()
    for match in MARKER.finditer(description):
        heading = re.split(r"[\n:：;；。·]|[.!?]\s", description[match.end():match.end() + 86])[0]
        if TITLE.search(heading):
            starts.add(match.end())
    # 部分广告直接使用「AI Engineer」或「AI Engineer:」作为分段标题。
    for match in PLAIN_HEADER.finditer(description):
        heading = match[1].strip()
        if any(title.end() == len(heading) for title in TITLE.finditer(heading)):
            starts.add(match.start(1))
    sections = sorted(starts)
    if len(sections) < 2 and not MULTIPLE.search(description):
        return description
    # 一条广告有多个岗位时，仅接受唯一、完整的岗位标题匹配，不能靠相似度猜子岗位。
    if not role:
        return ""
    selected = []
    sections.append(len(description))
    for start, end in zip(sections, sections[1:]):
        section = description[start:end]
        if re.match(re.escape(role) + r"(?=$|[\s:：·—(（-])", section, re.I):
            selected.append(section)
    return selected[0] if len(selected) == 1 else ""


def job_context(profile: dict, question: str, role: str, description: str) -> dict:
    """仅返回问题或岗位命中的原句，优先采用问题本身的词。"""
    from src.panel.semantic_answers import LOCAL, UNSAFE, identifiers_for
    identifiers = identifiers_for(profile)
    duration = duration_field(question)

    def safe(text: str) -> bool:
        folded = normalize("NFKC", text)
        # 年限题允许携带雇主要求的年数，其他敏感项仍在本地排除。
        check = TENURE.sub(" ", folded) if duration else folded
        if not text or LOCAL.search(check) or UNSAFE.search(folded) or PRIVATE.search(folded):
            return False
        return not any(contains(folded, name) for name in identifiers)

    result = {}
    role = (role or "").strip()
    if safe(role):
        result["role"] = role[:120]
    else:
        role = ""
    source = _section(role, description or "")
    query, title = _terms(question), _terms(role)
    scores = {}
    for sentence in re.split(r"[\r\n]+|(?<=[.!?;])\s+|(?<=[。！？；])", source):
        text = sentence.strip()
        # 扁平化页面会把汇报对象和第一句职责粘在一起，只保留明确的动作句。
        if re.search(r"\breports? to:", text, re.I):
            duty = re.search(r"\b(?:Build|Develop|Design|Maintain|Integrate|Implement|Deliver|Lead a)\s", text)
            if duty:
                text = text[duty.start():]
        if len(text) > 240 or text.casefold() == role.casefold() or not safe(text):
            continue
        words = _terms(text)
        score = 4 * len(words & query) + len(words & title)
        if score:
            scores[text] = score
    if scores:
        result["job_requirements"] = sorted(scores, key=scores.get, reverse=True)[:3]
    return result
