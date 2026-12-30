"""回放历史技术题的匿名题干。只用合成技能样本，禁止加载用户简历或进入投递流程。"""
import argparse
from datetime import datetime
import json

from src.harness.router import FLASH, Router
from src.panel.answer_fallback import supplement
from src.panel.answer_trace import file_trace


# 题干取自两站日志。JobsDB 未保留选项，二选一用 Yes/No 重建。
QUESTIONS = [
    ("jobsdb", "96704728", "Do you have experience using Microsoft Power Platform?"),
    ("jobsdb", "96452234", "Do you have experience using Microsoft Power Platform?"),
    ("jobsdb", "96547036", "Do you have experience using TypeScript?"),
    ("jobsdb", "96370992", "Do you have CI/CD experience?"),
    ("jobsdb", "96676547", "Do you have Data Integration experience?"),
    ("jobsdb", "96676547", "Do you have Infrastructure Management experience?"),
    ("jobsdb", "96480453", "Do you have Product Engineering experience?"),
    ("jobsdb", "96444978", "Do you have experience automating functional and non-functional tests?"),
    ("jobsdb", "96503110", "Have you worked in a role which requires experience with machine learning techniques?"),
    ("jobsdb", "96269001", "Do you have experience using REST APIs?"),
    ("linkedin", "4494100676", "Do you have hands‑on experience designing and deploying large language models?"),
    ("linkedin", "4480392918", "Please briefly describe your professional or personal experience with cryptocurrency / blockchain."),
    ("linkedin", "4494334860", "Please describe your experience with AI and large language models (LLMs)."),
]

# 虚构测试人，明确有一些工具经验，也明确有一些空缺。只把这些测试数据发给模型。
SAMPLE = {
    "answer_policy": "broad",
    "application_preferences": {"infer_related_skills": True},
    "experience_details": [{
        "position": "Test developer",
        "key_responsibilities": [
            "Shipped a TypeScript weather app. Integrated two data sources using REST APIs.",
            "Used continuous integration and delivery pipelines. Did not manage infrastructure.",
            "Wrote unit tests only. Trained a machine learning model to forecast rain.",
        ]}],
    "projects": [
        {"description": "Implemented a toy blockchain in a programming class."},
        {"description": "Prototyped a chatbot using a hosted LLM API, without training or deploying the LLM."},
    ],
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--online-synthetic", action="store_true", required=True)
    args = parser.parse_args()
    if not args.online_synthetic:
        return
    router = Router()
    batch = datetime.now().strftime("technical-synthetic-%Y%m%d-%H%M%S")
    print(batch, flush=True)

    def ask(instruction: str, payload: dict) -> str:
        reply = router.ask("technical_replay", instruction, payload, model=FLASH, tokens=460)
        return json.dumps(reply, ensure_ascii=False)

    for index, (platform, job_id, question) in enumerate(QUESTIONS):
        options = [] if question.endswith(".") else ["Yes", "No"]
        if index == 1:
            options.reverse()
        answer = supplement(SAMPLE, question, options, "radio" if options else "text", ask,
                            trace=file_trace(batch, platform, job_id, FLASH))
        print(index + 1, job_id, answer, flush=True)


if __name__ == "__main__":
    main()
