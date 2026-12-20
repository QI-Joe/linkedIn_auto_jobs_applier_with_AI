"""只有此适配器读取模型凭证。输入限于职位，不发送用户简历或表单。"""
from pathlib import Path

from src.panel.config import MODELS
from src.panel.screening import Decision, PANEL_SCREEN, local_reason, parse_decision, scoring_text
from src.utils.job import Job


class Screen:
    def __init__(self, model: str) -> None:
        from src.live_cli import ConfigValidator
        from src.utils.simplifed_gpt import SimplifedGPT

        provider, name, _ = MODELS[model]
        path = Path("env/secrets.yaml")
        settings = ConfigValidator.validate_yaml_file(path) if path.exists() else {}
        key = ConfigValidator.model_key(provider, settings)
        self.client = SimplifedGPT(key, name, provider=provider, temperature=0, timeout=30,
                                   max_tokens=192, max_retries=0)

    def evaluate(self, job: Job) -> Decision:
        reason = local_reason(job)
        if reason:
            return Decision(None, reason, "本地规则")
        message = f"Job title: {scoring_text(job.title)}\nJob description:\n{scoring_text(job.description)}"
        reply = self.client.llm.invoke([("system", PANEL_SCREEN), ("human", message)])
        return parse_decision(reply.content)
