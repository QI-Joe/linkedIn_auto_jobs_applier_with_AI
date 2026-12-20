"""只有此适配器读取模型凭证。输入限于职位，不发送用户简历或表单。"""
from pathlib import Path

from src.panel.config import MODELS
from src.utils.job import Job


class Screen:
    def __init__(self, model: str) -> None:
        from src.live_cli import ConfigValidator
        from src.utils.simplifed_gpt import SimplifedGPT

        provider, name, _ = MODELS[model]
        path = Path("env/secrets.yaml")
        settings = ConfigValidator.validate_yaml_file(path) if path.exists() else {}
        key = ConfigValidator.model_key(provider, settings)
        self.client = SimplifedGPT(key, name, provider=provider, temperature=0, timeout=30, max_retries=0)

    def accepts(self, job: Job) -> bool:
        info = {"title": job.title, "company": job.company, "description": job.description}
        return self.client._decide_apply_strategy(info)["apply_decision"]
