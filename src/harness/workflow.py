"""工作台与命令行共享材料入口，复用同一次筛选的经历编号和岗位原文。"""
from hashlib import sha256
import json
from pathlib import Path
import re

from src.harness.matcher import Matcher
from src.harness.prepare import create_draft, print_settings, render, save, validate_letter_mode
from src.harness.requirements import extract
from src.harness.router import ROOT, Router
from src.harness.screen import Profile, Verdict
from src.harness.writer import Selection, adapt, choose
from src.preparation.materials import digest
from src.utils.job import Job


# 清单已绑定筛选结果、CV 与求职信。这里再绑定其来源，避免复用同编号的其他版本。
SOURCE_FILES = ("job.json", "matcher.json", "selection.json", "manifest.json")


def fingerprint(data: dict) -> str:
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def destination(job: Job) -> Path:
    key = job.get_platform_data("job_id", "")
    if job.platform not in {"lever", "jobsdb", "linkedin"} or not re.fullmatch(r"[\da-f-]+", key, re.ASCII):
        raise ValueError("岗位来源或编号无效")
    return ROOT / "data_folder/harness/jobs" / job.platform / key


def letter_requirement(description: str) -> str:
    # 只采信明确要求。栏目名、建议和可选项均不能作为必填证据。
    text = " ".join(description.casefold().split())
    if re.search(r"optional|not required|no cover letter|无需|無需|可選|可选", text):
        return "unknown"
    required = (r"\bcover letter (?:is )?(?:mandatory|required)\b|\bmust (?:include|attach|submit) a cover letter\b"
                r"|(?:必須|必须|務必|务必)(?:提供|提交|附上)(?:一份)?(?:求職信|求职信)")
    return "required" if re.search(required, text) else "unknown"


def compare_headings(matcher: Matcher, master_id: str, master: dict, profile: Profile,
                     plan: Selection, requirements: dict, folder: Path) -> Profile:
    # 模型只能选经历。两个版本的小标题都由本机资料提供，分数不能放宽事实要求。
    candidate = profile.model_copy(deep=True)
    changed = []
    for key in plan.focus[:3]:
        fact = candidate.facts[key]
        if fact.focus_heading and fact.focus_heading != fact.heading:
            fact.heading = fact.focus_heading
            changed.append(key)
    if not changed:
        return profile
    alternative = adapt(master, candidate, plan)
    audit = matcher.call("validate_tailored_resume", source_resume_id=master_id, resume_data=alternative)
    if not audit["valid"] or audit["violations"] or audit["grounding_warnings"]:
        save(folder / "headings.json", dict(selected="original", validation=audit))
        return profile
    original = adapt(master, profile, plan)
    first = matcher.call("score_resume", resume_data=original, keywords=requirements)
    second = matcher.call("score_resume", resume_data=alternative, keywords=requirements)
    improved = second["overall_score"] > first["overall_score"]
    save(folder / "headings.json", dict(selected="specific" if improved else "original",
                                        proposed=changed, first=first, second=second))
    return candidate if improved else profile


def prepare_job(job: Job, profile: Profile, verdict: Verdict, router: Router, letter: str) -> Path:
    validate_letter_mode(job, letter)
    folder = destination(job)
    folder.mkdir(parents=True, exist_ok=True)
    if letter == "text" and any(path.name != "assessment.json" for path in folder.iterdir()):
        from src.jobsdb.text_application import DocumentCheck

        raise DocumentCheck("已有草稿或写入待核实，不能覆盖现有材料")
    if (folder / "matcher.json").exists():
        raise ValueError("已有草稿或写入待核实，请检查 matcher.json，禁止重复创建")
    if verdict.action not in ("strong", "stretch") or not verdict.assessment:
        raise ValueError("只有具备筛选证据的推荐岗位可以生成材料")
    if verdict.assessment.resume == "Chinese":
        raise ValueError("当前模板仅支持英文，中文材料须单独核对")
    matcher = Matcher()
    master_id = (ROOT / "env/matcher_id.txt").read_text(encoding="utf-8-sig").strip()
    source = matcher.call("get_resume", resume_id=master_id)
    if source["is_master"] is not True or source["resume_id"] != master_id:
        raise ValueError("本机主简历 ID 未核实")
    master = source["resume_data"]
    # 先单独提取雇主要求，避免候选人的履历影响用来比较的尺子。
    requirements = extract(job, router)
    plan = choose(job, profile, verdict, router)
    # 同一职位只允许一个进程进入写入阶段，防止并发运行产生重复材料。
    (folder / "matcher.json").touch(exist_ok=False)
    save(folder / "job.json", vars(job))
    save(folder / "selection.json", plan.model_dump())
    save(folder / "requirements.json", requirements)
    save(folder / "screen.json", verdict.report())
    selected = compare_headings(matcher, master_id, master, profile, plan, requirements, folder)
    report = create_draft(matcher, job, master_id, master, selected, plan, folder, requirements)
    before = matcher.call("verify_resume", resume_id=master_id, job_id=report["job_id"],
                          print_settings=print_settings(), max_pages=2)
    save(folder / "before.json", before)
    render(matcher, job, selected, master_id, master, plan, report, folder, letter,
           baseline=before["score"])
    if letter == "text":
        # 原始资料与印刷时选用的小标题可以不同。只保存摘要，不另存一份完整履历。
        save(folder / "source.json", dict(profile_sha256=fingerprint(profile.model_dump()),
                                         master_sha256=fingerprint(master),
                                         files={name: digest(folder / name) for name in SOURCE_FILES}))
    return folder


def ensure_jobsdb_draft(job: Job, profile: Profile, verdict: Verdict, router: Router) -> str:
    """没有写入痕迹时生成一次。有旧稿时仅核对，绝不自动覆盖或重放。"""
    # 页面模块也调用 destination，按需导入以保持其他平台的命令行独立。
    from src.jobsdb.text_application import (
        DocumentCheck, checked_file, job_documents, read_record, require_recommendation,
    )

    require_recommendation(job, profile, verdict)
    folder = destination(job)
    if folder.is_symlink() or folder.resolve() != folder.absolute() or (folder.exists() and not folder.is_dir()):
        raise DocumentCheck("本机材料目录指向异常，请先核对")
    files = {path.name for path in folder.iterdir()} if folder.exists() else set()
    if "assessment.json" in files:
        checked_file(folder, "assessment.json")
    if files <= {"assessment.json"}:
        try:
            prepare_job(job, profile, verdict, router, "text")
        except FileExistsError:
            raise DocumentCheck("此岗位已有其他写入，请先核对生成状态") from None
        job_documents(job)
        return "created"

    # 任何写入中断都保留原稿，缺少某个文件不能当作首次请求。
    if "manifest.json" not in files or "source.json" not in files or any(name.endswith(".tmp") for name in files):
        raise DocumentCheck("已有写入或旧稿缺少完整来源记录，请核对 manifest.json 和 source.json")
    job_documents(job)
    source = read_record(folder, "source.json")
    if source.get("files") != {name: digest(checked_file(folder, name)) for name in SOURCE_FILES}:
        raise DocumentCheck("草稿来源或清单已变化，请核对本机材料")
    if source.get("profile_sha256") != fingerprint(profile.model_dump()):
        raise DocumentCheck("本机经历或求职偏好已变化，请核对草稿")

    screen = read_record(folder, "screen.json")
    current = verdict.report()
    # 说明措辞可随每次复核改变，职责与经历的对应关系必须保持一致。
    if (screen.get("action") != current["action"] or screen.get("evidence") != current["evidence"]
            or screen.get("model_called") is not True
            or any(screen["audit"].get(k) != value for k, value in current["audit"].items() if k != "reason")):
        raise DocumentCheck("草稿推荐、职责或来源经历与当前复核不一致")
    record = read_record(folder, "matcher.json")
    master_id = (ROOT / "env/matcher_id.txt").read_text(encoding="utf-8-sig").strip()
    if (not master_id or record.get("master") != master_id or "pending" in record
            or not record.get("job_id") or not record.get("resume_id")):
        raise DocumentCheck("主简历已切换或草稿写入尚未完成")
    # 同一份主简历可以原地编辑。只读本机记录，不重新调用模型或写入 Matcher。
    master = Matcher().call("get_resume", resume_id=master_id)
    if (master.get("is_master") is not True or master.get("resume_id") != master_id
            or not isinstance(master.get("resume_data"), dict)
            or fingerprint(master["resume_data"]) != source.get("master_sha256")):
        raise DocumentCheck("主简历内容已变化或来源无法确认")
    return "reused"
