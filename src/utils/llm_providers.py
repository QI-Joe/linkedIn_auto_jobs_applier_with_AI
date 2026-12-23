"""
LLM provider interfaces for AIHawk.

Both DeepSeek and OpenRouter expose OpenAI-compatible chat-completions
endpoints, so a single ChatOpenAI-based adapter covers both; only ``base_url``,
default model, and environment variable differ. xAI uses its own ChatXAI client.

Usage::

    llm = create_llm("deepseek", api_key="sk-...")              # deepseek-flash
    llm = create_llm("openrouter", api_key="sk-or-...")        # deepseek/deepseek-v4-flash-0731
    llm = create_llm("deepseek", model="deepseek-v4-pro")

Environment variables (a custom api_key always wins)::

    DEEPSEEK_API_KEY / DEEPSEEK_KEY
    OPENROUTER_API_KEY / OPEN_ROUTER_API_KEY
"""

import os
from typing import Optional

from langchain_openai import ChatOpenAI
from langchain_core.language_models import BaseChatModel

DEFAULT_MODELS = {
    "xai": "grok-3-mini",
    "deepseek": "deepseek-flash",
    "openrouter": "deepseek/deepseek-v4-flash-0731",
}

# 本项目只需要短答案，限制 OpenRouter 遇到拥堵时切到昂贵的上游。
# 单位为美元 / 百万 token，request 是单次请求的额外固定费用上限。
ROUTER_CAPS = {
    "qwen/qwen4-35b-a3b": (0.03, 0.18),
    "deepseek/deepseek-v4-flash-0731": (0.06, 0.18),
    "qwen/qwen3.7-flash": (0.03, 0.13),
}

BASE_URLS = {
    "deepseek": "https://api.deepseek.com",
    "openrouter": "https://openrouter.ai/api/v1",
}

ENV_KEYS = {
    "xai": ("XAI_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY", "DEEPSEEK_KEY"),
    "openrouter": ("OPENROUTER_API_KEY", "OPEN_ROUTER_API_KEY"),
}


def get_api_key(provider: str) -> str:
    """Return the configured API key for ``provider`` or raise a clear error."""
    if provider not in ENV_KEYS:
        raise ValueError(f"unsupported provider {provider!r}")
    for name in ENV_KEYS[provider]:
        value = os.getenv(name)
        if value:
            return value
    raise ValueError(
        f"{provider} API key not found; set one of {', '.join(ENV_KEYS[provider])}"
    )


def create_llm(
    provider: str,
    *,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    temperature: float = 0.4,
    **kwargs,
) -> BaseChatModel:
    """
    Build a LangChain chat model for ``provider``.

    :param provider: ``"xai"``, ``"deepseek"`` or ``"openrouter"``.
    :param api_key: explicit key; falls back to the provider's env vars.
    :param model: override the provider's default model.
    :param temperature: sampling temperature (default 0.4, matching AIHawk).
    :param kwargs: forwarded to ``ChatOpenAI`` (e.g. ``max_tokens``).
    """
    if provider == "xai":
        from langchain_xai import ChatXAI
        return ChatXAI(model=model or DEFAULT_MODELS[provider], api_key=api_key or get_api_key(provider),
                       temperature=temperature, **kwargs)
    if provider not in BASE_URLS:
        raise ValueError(
            f"unsupported provider {provider!r}; choose from {sorted(BASE_URLS)}"
        )
    resolved = model or DEFAULT_MODELS[provider]
    if provider == "deepseek" and resolved == "deepseek-flash":
        # 评分和选项只有很短的输出。显式关闭默认的思考模式，减少额外用量。
        body = dict(kwargs.get("extra_body") or {})
        body.setdefault("thinking", {"type": "disabled"})
        kwargs["extra_body"] = body
    if provider == "openrouter":
        from src.harness.legacy_budget import protect

        protect(kwargs)
        body = dict(kwargs.get("extra_body") or {})
        routing = dict(body.get("provider") or {})
        routing["data_collection"] = "deny"
        routing["sort"] = "price"
        if resolved in ROUTER_CAPS:
            prompt, completion = ROUTER_CAPS[resolved]
            routing["max_price"] = {"prompt": prompt, "completion": completion, "request": 0}
            body["reasoning"] = {"effort": "none"}
            kwargs.setdefault("max_tokens", 64)
            kwargs.setdefault("max_retries", 0)
            kwargs.setdefault("timeout", 30)
        body["provider"] = routing
        kwargs["extra_body"] = body
    return ChatOpenAI(
        model=resolved,
        api_key=api_key or get_api_key(provider),
        base_url=BASE_URLS[provider],
        temperature=temperature,
        **kwargs,
    )
