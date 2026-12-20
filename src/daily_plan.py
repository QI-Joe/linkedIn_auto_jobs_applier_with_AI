"""按本机日期预览任务条件。这里没有浏览器操作、模型请求或提交入口。"""
from datetime import date
from pathlib import Path

import click

from src.live_cli import ConfigError, ConfigValidator
from src.preparation.history import DEFAULT_HISTORY, JobHistory, onsite_eligible
from src.utils.llm_providers import DEFAULT_MODELS
from src.utils.strings import DOCUMENT_STYLE
from src.utils.coverLetter import CoverLetterPDF


@click.command()
@click.option("--jobsdb", type=click.IntRange(min=0), default=30, show_default=True)
@click.option("--linkedin", type=click.IntRange(min=0), default=20, show_default=True)
@click.option("--daily-limit", type=click.IntRange(min=1), default=50, show_default=True)
@click.option("--day", help="预览日期 YYYY-MM-DD，默认系统当天")
@click.option("--provider", type=click.Choice(list(DEFAULT_MODELS)), default="xai", show_default=True)
@click.option("--model", help="覆盖默认模型")
@click.option("--style", type=click.Choice(list("ABCDEF")), default="B", show_default=True)
@click.option("--history", type=click.Path(dir_okay=False, path_type=Path), default=DEFAULT_HISTORY)
@click.option("--output", type=click.Path(file_okay=False, path_type=Path), default=Path("data_folder/output"))
def plan(jobsdb: int, linkedin: int, daily_limit: int, day: str | None, provider: str,
         model: str | None, style: str, history: Path, output: Path) -> None:
    """预览每日上限和本地输入。不会排程、写入配额或验证站点登录。"""
    try:
        when = date.fromisoformat(day) if day else date.today()
    except ValueError:
        raise click.BadParameter("请用 YYYY-MM-DD", param_hint="--day") from None
    limits = {"jobsdb": jobsdb, "linkedin": linkedin}
    click.echo(f"{when} 本地预览，不提交、不排程。两站共享 {daily_limit} 次。")
    if sum(limits.values()) > daily_limit:
        click.echo("两个目标合计超过共享上限，先运行的平台将先占用名额。")
    db = JobHistory(history, platform_limits=limits) if history.is_file() else None
    jobs = db.jobs() if db else []
    attempts = db.attempts(when) if db else set()
    if not db:
        click.echo("未找到历史库，不能确认以往投递。请先核对路径。")
    for platform, limit in limits.items():
        used = sum(key.startswith(platform + "/") for key in attempts)
        left = db.remaining(platform, daily_limit, when) if db else min(daily_limit, limit)
        count = sum(j.platform == platform and onsite_eligible(j) and bool(j.description) for j in jobs)
        click.echo(f"{platform} 已占 {used}/{limit}，剩余最多 {left} 次。库内未标记已投且有详情的站内岗位 {count} 个。")
    click.echo("历史岗位可能已过期，数量未经过适配评分。成功和待核实均占名额。")
    if jobsdb:
        path = Path("env/secrets.yaml")
        try:
            secrets = ConfigValidator.validate_yaml_file(path) if path.is_file() else {}
            ConfigValidator.model_key(provider, secrets)
            status = "已检测到密钥，未测试连通性或余额"
        except ConfigError as exc:
            status = str(exc)
        click.echo(f"JobsDB 模型 {provider} / {model or DEFAULT_MODELS[provider]}，{status}")
        required = ["config.yaml", "secrets.yaml", "plain_text_resume.yaml", "backup.yaml"]
        missing = [name for name in required if not (Path("env") / name).is_file()]
        if missing:
            click.echo("env 缺少 " + ", ".join(missing))
        resume = Path("document_folder") / (DOCUMENT_STYLE[style][0] + ".pdf")
        click.echo(f"{style} 版简历文件" + ("存在，站内缓存尚未核验" if resume.is_file() else "缺失"))
        try:
            CoverLetterPDF()._resolve_cover_letter_template_path(DOCUMENT_STYLE[style][1])
            click.echo(f"{style} 版求职信模板存在，需自行确认正文")
        except FileNotFoundError:
            click.echo(f"{style} 版求职信模板缺失")
    if linkedin:
        count = sum(1 for _ in output.glob("*/linkedin/*/*/manifest.json"))
        click.echo(f"LinkedIn 材料清单 {count} 份（含旧版本，未校验）。一次仅处理一个已核对材料包。")
