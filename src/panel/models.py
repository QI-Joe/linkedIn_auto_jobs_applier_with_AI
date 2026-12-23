"""只有此适配器读取模型凭证。筛选职位与技术答题共用同一供应商配置。"""
import json
from pathlib import Path

from src.panel.config import MODELS
from src.panel.screening import Decision, PANEL_SCREEN, assess_reply, local_reason, scoring_text
from src.utils.job import Job


def screening_prompt(path: Path) -> str:
    """只接受明确的在读状态，不把整份本地资料或任意指令送给模型。"""
    if not path.exists():
        return PANEL_SCREEN
    profile = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(profile, dict) or type(profile.get("postgraduate_enrolled")) is not bool:
        raise ValueError("screening_profile.json 的 postgraduate_enrolled 需要布尔值")
    if not profile["postgraduate_enrolled"]:
        return PANEL_SCREEN
    return PANEL_SCREEN + """
Confirmed candidate fact: currently enrolled in a postgraduate program
(master's or doctorate). Meets current student and master's-or-above enrollment
requirements. An existing degree does not contradict current enrollment.
Do not infer a specific degree, school, graduation date or full-time status."""


class Screen:
    prompt = PANEL_SCREEN
    router = None

    def __init__(self, model: str) -> None:
        if model == "harness":
            from src.harness.router import Router
            from src.harness.screen import Profile

            self.profile = Profile.load(Path("env/harness_profile.json"))
            self.router = Router()
            return
        from src.live_cli import ConfigValidator
        from src.utils.simplifed_gpt import SimplifedGPT

        self.prompt = screening_prompt(Path("env/screening_profile.json"))
        provider, name, _ = MODELS[model]
        path = Path("env/secrets.yaml")
        settings = ConfigValidator.validate_yaml_file(path) if path.exists() else {}
        key = ConfigValidator.model_key(provider, settings)
        self.client = SimplifedGPT(key, name, provider=provider, temperature=0, timeout=30,
                                   max_tokens=192, max_retries=0)

    def evaluate(self, job: Job) -> Decision:
        if self.router is not None:
            from src.harness.screen import evaluate

            verdict = evaluate(job, self.profile, self.router)
            audit = verdict.assessment
            return Decision(None, verdict.reason, audit.role if audit else "review",
                            audit.resume if audit else "AI", verdict.action, verdict.evidence,
                            model_called=verdict.model_called, verdict=verdict)
        reason = local_reason(job)
        if reason:
            return Decision(None, reason, "本地规则")
        message = f"Job title: {scoring_text(job.title)}\nJob description:\n{scoring_text(job.description)}"
        reply = self.client.llm.invoke([("system", self.prompt), ("human", message)])
        return assess_reply(job, reply.content)
