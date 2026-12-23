"""旧 LangChain 路径与双轮复核共用账本。在 HTTP 实际发出前核对最终参数。"""
import json

import httpx

from src.harness.router import Budget, reservation


def reserve(request: httpx.Request) -> None:
    from src.utils.llm_providers import ROUTER_CAPS

    if str(request.url) != "https://openrouter.ai/api/v1/chat/completions":
        raise ValueError("预算仅支持 OpenRouter 文本补全接口")
    data = json.loads(request.content)
    model = data["model"]
    if model not in ROUTER_CAPS:
        raise ValueError("模型尚未配置价格上限，未发送请求")
    prompt, output = ROUTER_CAPS[model]
    provider = data.get("provider", {})
    caps = dict(prompt=prompt, completion=output, request=0)
    if provider.get("max_price") != caps or provider.get("data_collection") != "deny":
        raise ValueError("请求缺少价格或数据保护设置")
    if data.get("stream") or data.get("n", 1) != 1 or data.get("plugins") or data.get("tools"):
        raise ValueError("只允许单次非流式文本请求")
    if any(not isinstance(row.get("content"), str) for row in data["messages"]):
        raise ValueError("预算仅覆盖纯文本消息")
    tokens = data.get("max_completion_tokens", data.get("max_tokens"))
    amount = reservation(len(request.content), tokens, prompt, output)
    request.extensions["budget_row"] = Budget().reserve("legacy", model, amount)


def settle(response: httpx.Response) -> None:
    if response.status_code != 200:
        return
    response.read()
    usage = response.json().get("usage")
    if not isinstance(usage, dict):
        raise ValueError("旧客户端缺少用量数据，保留预占")
    Budget().settle(response.request.extensions["budget_row"], usage)


async def reserve_async(request: httpx.Request) -> None:
    reserve(request)


async def settle_async(response: httpx.Response) -> None:
    await response.aread()
    settle(response)


def protect(kwargs: dict) -> None:
    # 将钩子绑定到专用的同步和异步客户端，兼容本地 MockTransport 测试。
    client = kwargs.get("http_client") or httpx.Client()
    async_client = kwargs.get("http_async_client") or httpx.AsyncClient()
    if reserve not in client.event_hooks["request"]:
        client.event_hooks["request"].append(reserve)
        client.event_hooks["response"].append(settle)
    if reserve_async not in async_client.event_hooks["request"]:
        async_client.event_hooks["request"].append(reserve_async)
        async_client.event_hooks["response"].append(settle_async)
    kwargs.update(http_client=client, http_async_client=async_client, max_retries=0)
