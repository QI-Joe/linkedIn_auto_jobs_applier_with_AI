"""从面板保存的岗位或公开 Lever 链接复核。显式选择 --draft 才会生成本机草稿。"""
import argparse
import json
import sys

from requests import RequestException

from src.harness import lever
from src.harness.prepare import save
from src.harness.router import Budget, ROOT, Router
from src.harness.screen import Profile, evaluate
from src.harness.workflow import destination, prepare_job, letter_requirement
from src.preparation.history import DEFAULT_HISTORY, JobHistory, onsite_eligible
from src.utils.job import Job


def stored_job(platform: str, key: str) -> Job:
    if not key.isascii() or not key.isdecimal() or not DEFAULT_HISTORY.is_file():
        raise ValueError("请先在工作台获取有效职位，确认本机历史库和数字职位 ID")
    job = JobHistory(DEFAULT_HISTORY).confirmed_detail(platform, key)
    if (not job or not onsite_eligible(job) or job.platform != platform
            or job.get_platform_data("job_id") != key):
        raise ValueError("岗位不存在、身份不符、非站内申请、已投递或结果待核实")
    return job


def run(job: Job, draft: bool, letter: str) -> int:
    from src.harness.candidate import load_profile
    from src.harness.application import ensure_materials
    from src.panel.resumes import select_resume

    onsite = job.platform in ("jobsdb", "linkedin")
    profile = load_profile() if onsite else Profile.load(ROOT / "env/harness_profile.json")
    router = Router()
    folder = destination(job)
    folder.mkdir(parents=True, exist_ok=True)
    print(folder)
    if draft and not onsite and (folder / "matcher.json").exists():
        raise ValueError("已有草稿或写入待核实，请检查 matcher.json，禁止重复创建")
    verdict = evaluate(job, profile, router)
    print(verdict.action, verdict.reason)
    save(folder / "assessment.json", verdict.report())
    if not draft or verdict.action not in ("strong", "stretch"):
        return 0
    if onsite:
        if letter in ("none", "required"):
            raise ValueError("站内草稿仅支持原版简历及纯文本求职信")
        choice, reason = select_resume(job, verdict.assessment.resume)
        ensure_materials(job, profile, verdict, router, choice)
        print(choice, reason, folder / "supplied", "未上传或提交")
        return 0
    if letter == "unknown":
        letter = letter_requirement(job.description)
    prepare_job(job, profile, verdict, router, letter)
    print("草稿已导出，请人工核对。未上传或提交。")
    if letter == "unknown":
        print("求职信要求未知，本次没有生成。")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--lever", help="香港职位的 https://jobs.lever.co/公司/职位ID 公开链接")
    inputs.add_argument("--platform", choices=["jobsdb", "linkedin"])
    inputs.add_argument("--budget", action="store_true", help="只读取本地用量，不连接模型")
    parser.add_argument("--job-id")
    parser.add_argument("--draft", action="store_true")
    parser.add_argument("--letter", choices=["text", "required", "none", "unknown"],
                        help="站内草稿使用纯文本。Lever 可用 required 导出 PDF，none 不生成，unknown 按原文判断")
    args = parser.parse_args(argv)
    if bool(args.platform) != bool(args.job_id):
        parser.error("--platform 和 --job-id 必须成对使用")
    if args.letter is not None and not args.draft:
        parser.error("--letter 需要 --draft")
    if args.letter == "text" and args.platform != "jobsdb":
        parser.error("--letter text 仅适用于 JobsDB")
    if args.letter is None:
        args.letter = "text" if args.draft and args.platform == "jobsdb" else "unknown"
    if args.budget:
        print(Budget().report())
        return 0
    try:
        job = lever.fetch(args.lever) if args.lever else stored_job(args.platform, args.job_id)
        return run(job, args.draft, args.letter)
    except (RequestException, KeyError, json.JSONDecodeError) as exc:
        print(f"外部服务连接或数据异常（{type(exc).__name__}），已停止", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"流程已停止 · {exc}", file=sys.stderr)
        return 1
    finally:
        print(Budget().report())


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
