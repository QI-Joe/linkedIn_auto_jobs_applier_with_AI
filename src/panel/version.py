"""按执行代码和答题规则计算标识。忽略用户资料、日志、数据及 Git 工作区状态。"""
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def fingerprint() -> str:
    digest = sha256()
    sources = list((ROOT / "src").rglob("*.py"))
    sources.extend((ROOT / "src/panel/static").glob("*.*"))
    sources.extend((ROOT / "src/frontend/static").glob("*.*"))
    sources.append(ROOT / "src/frontend/capture.js")
    sources.extend([ROOT / "skills/linkedin-answers/SKILL.md", ROOT / "inspect_job_snapshot.py"])
    for path in sorted(sources):
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


RUNNING = fingerprint()
