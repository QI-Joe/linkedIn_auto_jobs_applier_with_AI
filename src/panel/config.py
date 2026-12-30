"""面板和执行器共用的参数白名单。"""
from dataclasses import dataclass

HOURS = {"jobsdb": (24, 72, 168, 336, 408, 744), "linkedin": (1, 24, 168, 336, 720)}
MODELS = {
    "harness": ("openrouter", "DeepSeek Flash + Pro", "OpenRouter · 双轮复核"),
    "deepseek": ("deepseek", "deepseek-flash", "DeepSeek Flash · 官方"),
    "router": ("openrouter", "deepseek/deepseek-v4-flash-0731", "DeepSeek V4 Flash 0731 · OpenRouter"),
    "qwen4": ("openrouter", "qwen/qwen4-35b-a3b", "Qwen4 35B · OpenRouter"),
    "qwen": ("openrouter", "qwen/qwen3.7-flash", "Qwen 3.7 Flash · OpenRouter"),
    "grok": ("xai", "grok-3-mini", "Grok 3 Mini · xAI"),
}
DAILY_LIMIT = 50


@dataclass(frozen=True)
class Plan:
    platform: str
    keywords: tuple[str, ...]
    hours: int
    target: int
    model: str
    submit: bool
    headless: bool
    draft: bool = False
    auto_confirm: bool = False

    @classmethod
    def parse(cls, data: dict) -> "Plan":
        site, hours = data.get("platform"), data.get("hours")
        model, target = data.get("model", "deepseek"), data.get("target")
        words, submit = data.get("keywords"), data.get("submit", False)
        if not isinstance(site, str) or site not in HOURS or type(hours) is not int or hours not in HOURS[site]:
            raise ValueError("请选择平台支持的时间范围")
        if not isinstance(model, str) or model not in MODELS or type(submit) is not bool:
            raise ValueError("模型或提交模式无效")
        draft = data.get("draft", False)
        if type(draft) is not bool or (draft and model != "harness"):
            raise ValueError("自动生成本机草稿需要双轮复核")
        # 旧网页提交的是单轮配置，不能静默升级为会调用新服务的完整申请。
        if site == "jobsdb" and submit and not draft:
            raise ValueError("JobsDB 完整申请需要双轮复核和自动生成材料，请刷新工作台后选择完整申请")
        if site == "linkedin" and model == "harness" and submit:
            raise ValueError("LinkedIn 双轮复核仅支持筛选和生成草稿")
        # 老面板没有该字段，仍然逐份等待确认。只接受本批次明确的布尔值。
        auto_confirm = data.get("auto_confirm", False)
        if type(auto_confirm) is not bool or (auto_confirm and (site != "linkedin" or not submit)):
            raise ValueError("仅 LinkedIn 真实投递可以启用自动确认")
        # 不自动打开外部窗口；需要处理登录或验证时由用户显式选有头。
        headless = data.get("headless", True)
        if type(headless) is not bool:
            raise ValueError("浏览器模式无效")
        if type(target) is not int or not 1 <= target <= DAILY_LIMIT:
            raise ValueError("目标必须为 1 到 50 的整数")
        if not isinstance(words, list) or not 1 <= len(words) <= 10:
            raise ValueError("请提供 1 到 10 行关键词")
        queue = []
        for word in words:
            if not isinstance(word, str) or not word.isprintable() or not 1 <= len(word.strip()) <= 160:
                raise ValueError("每个关键词需要 1 到 160 个可见字符")
            if word.strip() not in queue:
                queue.append(word.strip())
        return cls(site, tuple(queue), hours, target, model, submit, headless, draft, auto_confirm)
