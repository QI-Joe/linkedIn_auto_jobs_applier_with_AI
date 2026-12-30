"""只选择用户的 PDF 原件。求职信与当前岗位、证据和原件绑定。"""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from src.harness.candidate import SOURCE, build_letter, candidate_name, load_profile
from src.harness.prepare import job_identity
from src.harness.router import Router
from src.harness.screen import Profile, Verdict
from src.harness.workflow import destination
from src.jobsdb.text_application import DocumentCheck, require_recommendation
from src.panel.resumes import resume_source
from src.preparation.materials import digest
from src.utils.job import Job


def binding(job: Job, choice: str, source: Path) -> dict:
    return dict(format=1, job=job_identity(job), resume=choice, pdf=digest(source), yaml=digest(SOURCE))


def job_documents(job: Job, choice: str) -> tuple[Path, str]:
    """上传前重新读盘。遇到旧材料或被改动的文件时，不覆盖也不上传。"""
    folder = destination(job) / "supplied"
    source = resume_source(choice)
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
        letter = (folder / "Cover-Letter.txt").read_bytes().decode("utf8")
    except (OSError, ValueError):
        raise DocumentCheck("本岗位求职信或材料清单 manifest.json 缺失、损坏") from None
    if (not isinstance(manifest, dict) or not letter.strip()
            or manifest.get("binding") != binding(job, choice, source)
            or manifest.get("letter") != sha256(letter.encode()).hexdigest()):
        raise DocumentCheck("职位、YAML、原版 PDF 或求职信已变化，请核对本机材料")
    return source, letter


def ensure_materials(job: Job, profile: Profile, verdict: Verdict | None, router: Router, choice: str) -> str:
    if job.platform == "jobsdb":
        if verdict is None:
            raise DocumentCheck("JobsDB 缺少岗位筛选结果")
        require_recommendation(job, profile, verdict)
    elif job.platform != "linkedin":
        raise DocumentCheck("不支持的申请平台")
    if choice == "Chinese":
        raise DocumentCheck("当前仅生成英文求职信，中文材料需人工确认")
    source = resume_source(choice)
    inputs = binding(job, choice, source)
    if profile != load_profile():
        raise DocumentCheck("筛选后主 YAML 已变化，请重新筛选")
    folder = destination(job) / "supplied"
    archive = folder.exists()
    if archive:
        # 原清单仍按旧绑定校验，保护手工修改。仅新格式自动稿可以直接复用。
        _, cached = job_documents(job, choice)
        record = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
        if folder.is_symlink() or not record.get("evidence"):
            raise DocumentCheck("原求职信无法安全归档，请核对")
        if record.get("letter_format") == 2 and job.company in cached and job.title in cached:
            return "reused"
    used: list[str] = []
    try:
        letter = build_letter(job, profile, verdict, router, candidate_name(), used=used)
    except ValueError as exc:
        # 预算和服务错误须暂停整轮。内容未通过只影响本岗位。
        if str(exc).startswith(("OpenRouter", "模型", "单次", "服务商", "找不到待核销")):
            raise
        raise DocumentCheck(f"求职信核验失败 · {exc}") from None
    if not letter.strip() or inputs != binding(job, choice, resume_source(choice)):
        raise DocumentCheck("信件为空或生成期间资料已变化")
    record = dict(binding=inputs, letter_format=2, evidence=used, letter=sha256(letter.encode()).hexdigest())
    folder.parent.mkdir(parents=True, exist_ok=True)
    # 两个文件同时就绪后才发布，避免中断留下半份申请。
    with TemporaryDirectory(dir=folder.parent) as tmp:
        staged = Path(tmp) / "supplied"
        staged.mkdir()
        (staged / "Cover-Letter.txt").write_bytes(letter.encode())
        (staged / "manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf8")
        if archive:
            job_documents(job, choice)
            folder.rename(folder.with_name("supplied-previous-" + uuid4().hex))
        staged.rename(folder)
    job_documents(job, choice)
    return "created"
