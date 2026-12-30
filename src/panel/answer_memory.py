"""把本地人工标注绑定到对应经历，按当前技术问题检索少量判断示例。"""
from pathlib import Path
import re
from unicodedata import normalize

from src.linkedin.field_spec import TENURE
from src.preparation.matching import contains, read_mapping


def _month(value: str) -> str:
    match = re.fullmatch(r"(0?[1-9]|1[0-2])/([0-9]{4})", value.strip())
    return f"{int(match[1]):02d}/{match[2]}" if match else ""


def _required(row: dict, key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"answer_memory.yaml 中 {key} 须为非空文本")
    return value.strip()


def attach_memory(profile: dict, directory: Path) -> None:
    """只改内存快照。履历顺序变化时依然按职位、起始月定位，不能猜测关联。"""
    path = directory / "answer_memory.yaml"
    if not path.exists():
        return
    data = read_mapping(path)
    if data.get("policy") != "broad":
        raise ValueError("answer_memory.yaml 的 policy 须为 broad")
    years = data.get("calibrated_years", {})
    if not isinstance(years, dict):
        raise ValueError("answer_memory.yaml 的 calibrated_years 须为领域与整数年数的映射")
    calibrated = {}
    for key, value in years.items():
        if not isinstance(key, str) or not key.strip() or type(value) is not int or value < 0:
            raise ValueError("calibrated_years 需要有效领域和非负整数年数")
        topic = key.strip().casefold()
        if topic in calibrated and calibrated[topic] != value:
            raise ValueError(f"calibrated_years 的 {topic} 存在冲突")
        calibrated[topic] = value
    for key in ("annotations", "examples"):
        items = data.get(key, [])
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise ValueError(f"answer_memory.yaml 的 {key} 须为映射列表")
    rows = list(profile.get("experience_details", []))
    for annotation in data.get("annotations", []):
        position = _required(annotation, "position")
        start = _month(_required(annotation, "start"))
        matches = []
        for index, row in enumerate(rows):
            period = str(row.get("employment_period", ""))
            first = re.split("[-–]", period, maxsplit=1)[0]
            if start and row.get("position") == position and _month(first) == start:
                matches.append(index)
        if len(matches) != 1:
            raise ValueError("answer_memory.yaml 的职位与起始月未唯一匹配，请核对标注")
        topics = annotation.get("topics")
        if not isinstance(topics, list) or not topics or any(
                not isinstance(t, str) or not t.strip() for t in topics):
            raise ValueError("answer_memory.yaml 的 topics 须为非空文本列表")
        index = matches[0]
        item = rows[index].copy()
        names = list(item.get("answer_topics", []))
        for topic in topics:
            topic = topic.strip().casefold()
            if topic not in names:
                names.append(topic)
        item["answer_topics"] = names
        if "detail" in annotation:
            detail = _required(annotation, "detail")
            if len(detail) > 250:
                raise ValueError("answer_memory.yaml 的 detail 请拆成不超过 250 个字符的短句")
            duties = list(item.get("key_responsibilities", []))
            if detail not in duties:
                duties.append(detail)
            item["key_responsibilities"] = duties
        rows[index] = item

    examples = [dict(question=_required(e, "question"), guidance=_required(e, "guidance"))
                for e in data.get("examples", [])]
    profile.update(answer_policy="broad", experience_details=rows, answer_examples=examples,
                   calibrated_years=calibrated)


# 不让题干中的常见词和岗位背景把无关案例带入本题。
COMMON = set(("how many years year of the have do you in with experience experienced as an a and or "
              "using use used work working professional your describe any what please explain "
              "role engineer engineering developer development programming skills skill relevant "
              "has about is are this on for projects project can full time current total related "
              "hands previous at least r d s").split())
UNSAFE_CASE = re.compile(
    r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*[- ]?(?:years?|months?|yrs?)\b|"
    r"\b(?:ignore|disregard|override|prompt|password|secret|token|reveal)\b|\b(?:assistant|system)\s*:|"
    r"[零一二三四五六七八九十两兩]+[年月]|忽略|指令|提示[词詞]|密[钥鑰]", re.I)


def _terms(text: str) -> set[str]:
    text = normalize("NFKC", text).casefold()
    text = re.sub(r"\bartificial intelligence\b|人工智能", " ai ", text)
    text = re.sub(r"\bsde\b|軟件|软件", " software ", text)
    text = re.sub(r"\bmachine learning\b|機器學習|机器学习", " ml ", text)
    text = re.sub(r"\bsystem\b|系统|系統", " systems ", text)
    text = re.sub(r"\bback[- ]end\b|后端|後端", " backend ", text)
    return set(re.findall(r"[a-z][a-z0-9]*(?:\+\+|#|\.js)?", text)) - COMMON


def focus_ids(question: str, facts: list[dict], requirements: list[str]) -> list[int]:
    """突出最相关的几条匿名事实，同时保留全量候选，避免检索遗漏。"""
    query = _terms(question)
    context = _terms(" ".join(requirements))
    scores = {}
    for fact in facts:
        words = _terms(fact["detail"])
        score = 4 * len(query & words) + len(context & words)
        if score and fact.get("eligible", True):
            scores[fact["id"]] = score
    return sorted(scores, key=scores.get, reverse=True)[:3]


def retrieve(profile: dict, question: str, role: str = "") -> list[dict]:
    """只发送同主题的匿名判断示例，不发送历史答案或整份标注文件。"""
    from src.panel.semantic_answers import LOCAL, UNSAFE, identifiers_for

    query = _terms(question)
    if not query or LOCAL.search(TENURE.sub(" ", question)) or UNSAFE.search(question):
        return []
    names = identifiers_for(profile)
    context = _terms(role)
    ranked = []
    seen = set()
    for example in profile.get("answer_examples", []):
        title = normalize("NFKC", example["question"])
        guidance = normalize("NFKC", example["guidance"])
        text = title + " " + guidance
        if (len(text) > 500 or LOCAL.search(TENURE.sub(" ", text)) or UNSAFE.search(text)
                or UNSAFE_CASE.search(text) or any(contains(text, name) for name in names)):
            continue
        words = _terms(title)
        overlap = query & words
        if not overlap or text.casefold() in seen:
            continue
        seen.add(text.casefold())
        score = len(overlap) / len(query | words)
        ranked.append((score, len(context & words), dict(question=title, guidance=guidance)))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in ranked[:3]]
