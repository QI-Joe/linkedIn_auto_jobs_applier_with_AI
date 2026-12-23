"""工作台与命令行共享材料入口，复用同一次筛选的经历编号和岗位原文。"""
from pathlib import Path
import re

from src.harness.matcher import Matcher
from src.harness.prepare import create_draft, print_settings, render, save, validate_letter_mode
from src.harness.requirements import extract
from src.harness.router import ROOT, Router
from src.harness.screen import Profile, Verdict
from src.harness.writer import Selection, adapt, choose
from src.utils.job import Job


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
    profile = compare_headings(matcher, master_id, master, profile, plan, requirements, folder)
    report = create_draft(matcher, job, master_id, master, profile, plan, folder, requirements)
    before = matcher.call("verify_resume", resume_id=master_id, job_id=report["job_id"],
                          print_settings=print_settings(), max_pages=2)
    save(folder / "before.json", before)
    render(matcher, job, profile, master_id, master, plan, report, folder, letter,
           baseline=before["score"])
    return folder
