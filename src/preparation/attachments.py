"""附件对外只显示用途和公司。版本信息仅在本机维护。"""
import json
from pathlib import Path
import re
import unicodedata

from src.preparation.materials import digest


def letter_name(company: str) -> str:
    value = "".join(" " if unicodedata.category(c).startswith("C") else c for c in company)
    value = re.sub(r'[<>:"/\\|?*]+', " ", value)
    clean = " ".join(value.split())[:80].strip(" .")
    return ("Cover Letter - " + clean if clean else "Cover Letter") + ".pdf"


def resume_name(source: Path) -> str:
    if source.suffix.lower() not in {".pdf", ".docx"}:
        raise ValueError("无法识别简历格式")
    return "Resume" + source.suffix.lower()


class CacheConflict(ValueError):
    """有一次上传记录但无法安全确认当前版本，不能再次上传。"""


class UploadRecord:
    """每个平台每个版本只允许首次上传。上传中断的记录也保留，避免盲目重试。"""

    def __init__(self, platform: str, source: Path, root: Path = Path("data_folder/resume_versions")) -> None:
        self.path = root / platform / (digest(source) + ".json")

    def identifier(self) -> str:
        if not self.path.exists():
            return ""
        return json.loads(self.path.read_text(encoding="utf-8"))["document_id"]

    def reserve(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.path.open("x", encoding="utf-8") as file:
                json.dump({"document_id": ""}, file)
        except FileExistsError:
            raise CacheConflict("此版本已尝试上传，无法核验站内缓存，已阻止重复上传") from None

    def confirm(self, document_id: str) -> None:
        self.path.write_text(json.dumps({"document_id": document_id}), encoding="utf-8")
