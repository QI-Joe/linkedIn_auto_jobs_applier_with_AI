"""组装仅供本地复核的草稿。申请状态只由平台回执决定。"""
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile

from src.harness.layout import inspect_pdf
from src.harness.matcher import Matcher
from src.harness.screen import Profile
from src.harness.writer import Selection, adapt, letter_text
from src.preparation.materials import digest
from src.utils.job import Job


def job_identity(job: Job) -> dict[str, str]:
    """使用平台原始编号和未截断正文，避免把同名岗位的附件混用。"""
    return dict(platform=job.platform, job_id=job.get_platform_data("job_id", ""),
                title=job.title, company=job.company,
                description_sha256=sha256(job.description.encode("utf-8")).hexdigest())


def validate_letter_mode(job: Job, letter: str) -> None:
    if letter not in {"required", "none", "unknown", "text"}:
        raise ValueError("求职信模式无效")
    if letter == "text":
        key = job.get_platform_data("job_id")
        if (job.platform != "jobsdb" or not isinstance(key, str) or not key.isascii()
                or not key.isdecimal() or not job.description.strip()):
            raise ValueError("纯文本求职信需要 JobsDB 的数字职位编号和岗位原文")


def save(path: Path, data: dict) -> None:
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    pending.replace(path)


def print_settings(spacing: int = 3, height: int = 4) -> dict:
    return dict(pageSize="LETTER", template="latex", fontSize=4, lineHeight=height,
                itemSpacing=spacing, sectionSpacing=spacing, marginTop=15, marginBottom=15,
                marginLeft=15, marginRight=15, listSkills="comma", listLanguages="comma",
                listAwards="comma", listCertifications="comma")


def create_draft(matcher: Matcher, job: Job, master_id: str, master: dict, profile: Profile,
                 plan: Selection, folder: Path, requirements: dict) -> dict:
    prepared = adapt(master, profile, plan)
    # 超时后上游可能已保存成功。保留阶段标记，不自动重放写入。
    status = folder / "matcher.json"
    save(status, dict(pending="add_job", master=master_id))
    posting = matcher.call("add_job", job_description=job.description, role=job.title,
                           company=job.company, keywords=requirements)
    save(status, dict(pending="tailor", master=master_id, job_id=posting["job_id"]))
    report = matcher.tailor(master_id, posting["job_id"], prepared, print_settings())
    save(folder / "report.json", report)
    save(status, dict(master=master_id, job_id=posting["job_id"], resume_id=report["resume_id"]))
    return report


def fit_cv(matcher: Matcher, report: dict, profile: Profile, folder: Path) -> dict:
    settings = print_settings()
    required = tuple(item.detail for item in profile.facts.values())
    for attempt in range(1, 4):
        path = folder / f"cv-{attempt}.pdf"
        matcher.pdf(report["resume_id"], path, settings)
        measured = inspect_pdf(path, 2, 15, required=required)
        check = dict(settings=settings, **measured)
        save(path.with_suffix(".json"), check)
        if measured["passed"]:
            verification = matcher.call("verify_resume", resume_id=report["resume_id"], job_id=report["job_id"],
                                        print_settings=settings, max_pages=2)
            save(folder / "verify.json", verification)
            if verification["issues"] or verification["page_count"] != 2:
                raise ValueError("上游复检未通过，请核对 verify.json")
            check["score"] = verification.get("score")
            copyfile(path, folder / "CV.pdf")
            return check
        if "missing_text" in measured["issues"]:
            raise ValueError("CV 正文不完整，请核对主简历版本和 PDF")
        # 仅调版面，保留所有原始经历。由实际页数决定调整方向。
        compact = len(measured["pages"]) > 2 or any("overflow" in issue for issue in measured["issues"])
        step = -1 if compact else 1
        settings = print_settings(settings["itemSpacing"] + step, 4 + step if attempt == 2 else 4)
    raise ValueError("三次打印仍未达到两页填充要求，保留各版待复核")


def checked_letter(matcher: Matcher, job: Job, name: str, profile: Profile, plan: Selection,
                   count: int, folder: Path) -> str:
    # 两种输出共用离线事实核对。仅校验摘录，不把姓名和整封求职信交给检查器。
    body = letter_text(job, name, profile, plan, count)
    rows = []
    for key in plan.focus[:count]:
        fact = profile.facts[key]
        rows.append(dict(id=key, before=fact.detail, after=fact.letter))
    problems = matcher.call("check_facts", rows=rows)
    if problems:
        save(folder / "letter-warnings.json", problems)
        raise ValueError("求职信技术术语或数字与原始经历不符，请核对段落")
    return body


def fit_letter(matcher: Matcher, resume_id: str, job: Job, name: str, profile: Profile,
               plan: Selection, folder: Path) -> dict:
    count = min(4, len(plan.focus))
    width_margin = 10
    for attempt in range(1, 4):
        body = checked_letter(matcher, job, name, profile, plan, count, folder)
        matcher.call("set_cover_letter", resume_id=resume_id, content=body)
        path = folder / f"letter-{attempt}.pdf"
        settings = dict(horizontal=width_margin)
        matcher.pdf(resume_id, path, settings, letter=True)
        required = tuple(line for line in body.splitlines() if line.strip())
        measured = inspect_pdf(path, 1, 25, required=required)
        check = dict(settings=settings, count=count, **measured)
        save(path.with_suffix(".json"), check)
        if measured["passed"]:
            copyfile(path, folder / "Cover-Letter.pdf")
            return check
        if "missing_text" in measured["issues"]:
            raise ValueError("求职信内容与预览不一致，停止")
        step = -1 if len(measured["pages"]) > 1 else 1
        if attempt == 1:
            width_margin += step * 4
        else:
            count = max(2, min(len(plan.focus), count + step))
            width_margin = 10
    raise ValueError("求职信未达到一页要求，请检查保留的三版预览")


def render(matcher: Matcher, job: Job, profile: Profile, master_id: str, master: dict,
           plan: Selection, report: dict, folder: Path, letter: str, *, baseline: dict | None = None) -> dict:
    validate_letter_mode(job, letter)
    draft = report["resume"]
    validation = report["validation"]
    if (report["saved"] is not True or draft["is_master"] is not False or draft.get("application_id")
            or draft["resume_id"] == master_id
            or draft["parent_id"] != master_id or draft["resume_id"] != report["resume_id"]):
        raise ValueError("草稿来源或投递标记异常")
    if not validation["valid"] or validation["violations"] or validation["grounding_warnings"]:
        raise ValueError("草稿未通过 Resume Matcher 的事实核对")
    resume_id = draft["resume_id"]
    stored = matcher.call("get_resume", resume_id=resume_id)
    if stored["is_master"] or stored["parent_id"] != master_id or stored["resume_id"] != resume_id:
        raise ValueError("无法核实本地草稿来源")
    if stored["resume_data"] != adapt(master, profile, plan):
        raise ValueError("草稿与本地确认内容不一致，请检查 Resume Matcher 的修改")
    result = dict(**job_identity(job), status="draft", submitted=False, resume_id=resume_id, letter=letter,
                  cv=fit_cv(matcher, report, profile, folder))
    files = {"CV.pdf": digest(folder / "CV.pdf")}
    if letter == "required":
        result["cover"] = fit_letter(matcher, resume_id, job, master["personalInfo"]["name"],
                                     profile, plan, folder)
        files["Cover-Letter.pdf"] = digest(folder / "Cover-Letter.pdf")
    elif letter == "text":
        # JobsDB 文本框不需要 PDF。核验完成前不落盘，也不写入 Resume Matcher。
        body = checked_letter(matcher, job, master["personalInfo"]["name"], profile, plan,
                              min(4, len(plan.focus)), folder)
        path = folder / "Cover-Letter.txt"
        with path.open("xb") as file:
            file.write(body.encode("utf-8"))
        files[path.name] = digest(path)
    result["files"] = files
    if letter == "text" and (folder / "screen.json").is_file():
        result["screen_sha256"] = digest(folder / "screen.json")
    if baseline is not None:
        # 模板可读性与岗位适配度分开。不得通过增加未证实的关键词提高分数。
        score = result["cv"]["score"]
        result["comparison"] = dict(before=baseline["overall_score"], after=score["overall_score"],
                                    missing=score["missing_keywords"], review_required=True)
        print("Resume Matcher 主简历 / 草稿", baseline["overall_score"], score["overall_score"])
    save(folder / "manifest.json", result)
    return result
