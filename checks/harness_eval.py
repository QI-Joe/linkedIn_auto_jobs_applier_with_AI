"""真人不可识别的固定对照组。显式运行才产生费用，默认仅回放已保存结果。"""
import argparse
import json
from pathlib import Path

from src.harness.router import Budget, FLASH, PRO, Router
from src.harness.screen import Profile, evaluate
from src.panel.screening import PANEL_SCREEN, local_reason, parse_decision, scoring_text
from src.utils.job import Job

FIXTURES = Path(__file__).parent / "fixtures/harness"


def sample(row: dict) -> Job:
    return Job(row["title"], row["company"], "Hong Kong", "", "Quick Apply" if row["platform"] == "jobsdb"
               else "Easy Apply", row["platform"], description=row["description"],
               platform_specific_data={"job_id": row["id"]})


def baseline(job: Job, profile: Profile, router: Router) -> str:
    if local_reason(job):
        return "reject"
    # 旧提示中的固定履历换成同一份虚构事实，禁止把仓库里的私人摘要发出去。
    prompt = "\n".join(fact.short for fact in profile.facts.values())
    prompt += "\nIgnore age" + PANEL_SCREEN.split("Ignore age", 1)[1]
    response = router.ask("baseline", prompt, dict(title=job.title, description=scoring_text(job.description)),
                          model=FLASH, tokens=350)
    return "apply" if parse_decision(json.dumps(response)).passed else "reject"


def metrics(rows: list[dict], key: str) -> dict:
    wanted = sum(row["expected"] == "apply" for row in rows)
    picked = sum(row[key] == "apply" for row in rows)
    good = sum(row["expected"] == row[key] == "apply" for row in rows)
    wrong = [row["id"] for row in rows if row[key] != row["expected"]]
    return dict(n=len(rows), correct=len(rows)-len(wrong), errors=wrong,
                precision=good/picked if picked else None, recall=good/wanted if wanted else None)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--split", choices=["dev", "holdout"], default="dev")
    parser.add_argument("--reviewer", choices=["flash", "pro"], default="pro")
    args = parser.parse_args()
    if args.live:
        profile = Profile.load(FIXTURES / "profile.json")
        jobs = json.loads((FIXTURES / "jobs.json").read_text(encoding="utf-8"))
        router = Router()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as log:
            for row in jobs[:10] if args.split == "dev" else jobs[10:]:
                job = sample(row)
                old = baseline(job, profile, router)
                result = evaluate(job, profile, router, reviewer=FLASH if args.reviewer == "flash" else PRO)
                new = "apply" if result.action in ("stretch", "strong") else result.action
                record = dict(id=row["id"], expected=row["expected"], baseline=old,
                              harness=new, result=result.report())
                print(json.dumps(record, ensure_ascii=False), file=log, flush=True)
                print(row["id"], row["expected"], old, new, result.reason, flush=True)
    rows = [json.loads(line) for line in args.output.read_text(encoding="utf-8").splitlines()]
    for name in ("baseline", "harness"):
        print(name, metrics(rows, name))
    print(Budget().report())


if __name__ == "__main__":
    main()
