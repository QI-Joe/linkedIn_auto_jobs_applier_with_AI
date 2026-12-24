"""两平台共用的用户原版 PDF 清单和逐岗选版。"""
from pathlib import Path, PureWindowsPath
import re

from src.preparation.matching import read_mapping
from src.preparation.materials import check_resume
from src.utils.job import Job
from src.utils.strings import DOCUMENT_STYLE


STYLES = {"AI": "A", "Software": "B", "Chinese": "F"}
DEFAULT_FILES = {key: DOCUMENT_STYLE[style][0] + ".pdf" for key, style in STYLES.items()}
DEFAULT_FILES["Agent"] = "Agent.pdf"


def _catalog(root: Path) -> tuple[dict[str, Path], dict[str, list[str]]]:
    """只认内置文件名和用户显式登记的原件，避免误用投递副本或求职信。"""
    profile = root.parent / "env" / "plain_text_resume.yaml"
    configured = read_mapping(profile).get("resume_versions", {}) if profile.exists() else {}
    if not isinstance(configured, dict):
        raise ValueError("resume_versions 须为版本映射")
    names = DEFAULT_FILES.copy()
    keywords = {}
    for key, spec in configured.items():
        if not isinstance(key, str) or not re.fullmatch(r"[\w-]{1,40}", key):
            raise ValueError("简历版本名限 1 至 40 个文字、数字、下划线或短横线")
        if key.casefold() in {name.casefold() for name in names if name != key}:
            raise ValueError("简历版本名大小写冲突，请检查 resume_versions")
        if not isinstance(spec, dict) or set(spec) - {"file", "keywords"}:
            raise ValueError(f"{key} 仅支持 file 和 keywords 字段")
        name = spec.get("file")
        if (not isinstance(name, str) or PureWindowsPath(name).name != name
                or ":" in name or Path(name).suffix.lower() != ".pdf"):
            raise ValueError(f"{key} 须指定 document_folder 顶层 PDF 文件名")
        terms = spec.get("keywords", [])
        if not isinstance(terms, list) or any(not isinstance(t, str) or not t.strip() for t in terms):
            raise ValueError(f"{key} 的 keywords 须为非空词语组成的列表")
        if not terms and key not in DEFAULT_FILES:
            raise ValueError(f"请为自定义简历 {key} 设置 keywords")
        if key == "Chinese" and terms:
            raise ValueError("中文版仅用于明确要求中文简历的岗位，不能设置 keywords")
        names[key] = name
        keywords[key] = [t.strip() for t in terms]

    files = {}
    for key, name in names.items():
        path = root / name
        if path.is_symlink():
            raise ValueError(f"{key} 简历须为本地原件")
        if not path.is_file():
            if key in configured:
                raise FileNotFoundError(f"已登记的 {key} 简历不存在，请检查 resume_versions")
            continue
        check_resume(path)
        files[key] = path
    return files, keywords


def available_resumes(root: Path = Path("document_folder")) -> dict[str, Path]:
    """返回通过 PDF 检查的版本及其原件路径。"""
    return _catalog(root)[0]


def resume_source(choice: str, root: Path = Path("document_folder")) -> Path:
    """确认版本后只取该版本，防止准备或重试时静默换版。"""
    files = available_resumes(root)
    if choice not in files:
        raise FileNotFoundError(f"缺少 {choice} 原版简历")
    return files[choice]


CHINESE = re.compile(
    r"中文(?:版)?\s*(?:簡歷|简历|履歷|履历|CV|resume)|"
    r"\bchinese\s+(?:cv|résumé|resume)\b|\b(?:cv|résumé|resume)\s+in\s+chinese\b", re.I,
)
AGENT = re.compile(
    r"(?<![a-z0-9])(?:(?:ai|llm|multi|autonomous)[ -]?agents?|agentic|agent (?:engineer|developer|"
    r"framework|orchestration)|langgraph|crewai|tool[ -]calling|model context protocol|mcp (?:server|tools?))"
    r"(?![a-z0-9])|智能[体體]|工具[调調]用|agent\s*(?:工程|開發|开发|編排|编排)", re.I,
)
AI = re.compile(
    r"(?<![a-z0-9])(?:ai|ml|llms?|machine learning|deep learning|artificial intelligence|data engineer(?:ing)?|data scien\w*|"
    r"computer vision|nlp|rag|robotics?|generative ai|genai|model training|fine[- ]tuning)(?![a-z0-9])"
    r"|人工智能|人工智慧|机器学习|機器學習|大模型|算法", re.I,
)
SOFTWARE = re.compile(
    r"\b(?:software|back[ -]?end|front[ -]?end|full[ -]?stack|web development|"
    r"devops|microservices?|mobile app|infrastructure)\b|[软軟][件體]|前端|[后後]端|全[栈棧]", re.I,
)
OPTIONAL = re.compile(
    r"\b(?:nice[- ]to[- ]have|optional|a (?:plus|bonus)|not required|preferred)\b|加分[项項]|非必[须須]", re.I,
)


def _preference(job: Job, suggested: str, keywords: dict[str, list[str]]) -> tuple[str, str]:
    """用户关键词按字面匹配，优先识别比通用 AI 和软件标题更具体的方向。"""
    # 只在句子级排除明确的加分项，避免把后端职位上一句可选的 Agent 技能当主业。
    core = re.split(r"\b(?:preferred qualifications|nice[- ]to[- ]haves?)(?![a-z])|加分[项項][:：]",
                    job.description, maxsplit=1, flags=re.I)[0]
    duties = " ".join(line for line in re.split(r"[\n。；;]|\.\s+", core) if not OPTIONAL.search(line))
    fields = [("职位名", job.title), ("职位描述", duties)]
    for label, text in fields:
        for key, terms in keywords.items():
            if any(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text, re.I) for term in terms):
                return key, f"{label}匹配 {key} 的自定义关键词"
        if AGENT.search(text):
            return "Agent", f"{label}涉及智能体开发"
    for label, text in fields:
        ai, software = AI.search(text), SOFTWARE.search(text)
        if ai and not software:
            return "AI", f"{label}匹配 AI 方向"
        if software and not ai:
            return "Software", f"{label}匹配软件工程方向"
    if suggested in {"Software", "AI", "Agent"}:
        return suggested, f"按岗位职责评估建议选择 {suggested}"
    return "AI", "方向不明确，默认使用 AI 版"


def select_resume(job: Job, suggested: str, root: Path = Path("document_folder")) -> tuple[str, str]:
    """返回本次投递版本及中文理由。明确要求中文版时不允许换成英文。"""
    files, keywords = _catalog(root)
    if suggested == "Chinese" or CHINESE.search(job.title) or CHINESE.search(job.description):
        if "Chinese" not in files:
            raise FileNotFoundError("岗位要求中文简历，缺少 Chinese 原件")
        return "Chinese", "岗位要求中文简历"
    choice, reason = _preference(job, suggested, keywords)
    if choice in files:
        return choice, reason
    for alternative in ("AI", "Software"):
        if alternative in files:
            return alternative, f"{reason}，缺少 {choice} 专版，改用 {alternative} 版"
    raise FileNotFoundError(f"缺少 {choice} 版及可替用的英文简历")
