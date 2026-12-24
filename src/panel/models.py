"""只有此适配器读取模型凭证。筛选职位与技术答题共用同一供应商配置。"""
from pathlib import Path

from src.panel.config import MODELS
from src.panel.screening import Decision, PANEL_SCREEN, assess_reply, local_reason, scoring_text
from src.utils.job import Job


def screening_prompt(path: Path) -> str:
    """只传技术证据和在读状态，不发送私人资料或投递偏好。"""
    from src.harness.candidate import load_profile
    from src.panel.profile_answers import postgraduate_enrolled

    profile = load_profile(path)
    facts = [fact.detail for fact in profile.facts.values()]
    facts.extend(s for s in profile.eligibility if s != "not currently enrolled as a postgraduate")
    status = "currently enrolled" if postgraduate_enrolled(path.parent) else "not currently enrolled"
    return PANEL_SCREEN + f"\nConfirmed postgraduate status: {status}.\nCandidate evidence:\n" + "\n".join(facts)


class Screen:
    prompt = PANEL_SCREEN
    router = None

    def __init__(self, model: str) -> None:
        if model == "harness":
            from src.harness.router import Router
            from src.harness.candidate import load_profile

            self.profile = load_profile()
            self.router = Router(retries=1)
            return
        from src.live_cli import ConfigValidator
        from src.utils.simplifed_gpt import SimplifedGPT

        self.prompt = screening_prompt(Path("env/plain_text_resume.yaml"))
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
