"""配置路由测试。构造本地对象，不调用远程模型。"""
import importlib.util
import json

import httpx
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.live_cli import ConfigValidator, ConfigError


class ProviderTests(unittest.TestCase):
    def test_keys_are_provider_specific(self) -> None:
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            config = Path(folder) / "test.yaml"
            config.write_text("email: a@example.com\npassword: pass\nopenai_api_key: old\n", encoding="utf8")
            self.assertEqual(ConfigValidator.validate_secrets(config)[2], "old")
            with self.assertRaises(ConfigError):
                ConfigValidator.validate_secrets(config, "deepseek")
            os.environ["DEEPSEEK_API_KEY"] = "test-ds"
            os.environ["XAI_API_KEY"] = "test-xai"
            self.assertEqual(ConfigValidator.validate_secrets(config, "deepseek")[2], "test-ds")
            self.assertEqual(ConfigValidator.validate_secrets(config, "xai")[2], "test-xai")

    @unittest.skipUnless(importlib.util.find_spec("langchain_xai") and importlib.util.find_spec("langchain_openai"),
                         "需要完整的模型依赖")
    def test_model_binding(self) -> None:
        from src.utils.simplifed_gpt import SimplifedGPT
        for provider in ("deepseek", "xai", "openrouter"):
            answerer = SimplifedGPT("test-local-only", model_name="local-demo", provider=provider)
            self.assertEqual(answerer.llm.model_name, "local-demo")
            with patch.object(answerer, "_create_chain") as chain:
                chain.return_value.invoke.return_value = "B"
                info = {"title": "Original", "detailed_page": {"Intro": "Engineer"}}
                self.assertEqual(answerer.job_info_parser(info)["selected_document_index"], "B")
                self.assertEqual(info["title"], "Original")
                chain.return_value.invoke.assert_called_once()

    @unittest.skipUnless(importlib.util.find_spec("langchain_openai"), "需要模型依赖")
    def test_local_answer_chains(self) -> None:
        from types import SimpleNamespace
        from langchain_core.runnables import RunnableLambda
        from src.utils.simplifed_gpt import SimplifedGPT
        replies = iter(["8", "B", "Languages", "A", "Unknown", "12"])
        with patch("src.utils.simplifed_gpt.create_llm", return_value=RunnableLambda(lambda _: next(replies))):
            answerer = SimplifedGPT("fake")
        answerer.set_job_application_profile(SimpleNamespace(languages="English"))
        job = {"title": "Engineer", "detailed_page": {"Intro": "Deliver Python APIs and build tools for LLM evaluation."}}
        self.assertTrue(answerer._decide_apply_strategy(job)["apply_decision"])
        self.assertEqual(answerer.job_info_parser(job)["selected_document_index"], "B")
        question = {"Question": "Language?", "options": {"A": "English"}}
        self.assertEqual(answerer.standard_simplified_profile_chain(question), ["A"])
        with self.assertRaises(ValueError):
            answerer.standard_simplified_profile_chain(question)
        with self.assertRaises(ValueError):
            answerer._decide_apply_strategy(job)
        self.assertFalse(job["apply_decision"])
        job["description"] = "This position requires at least 5 years of professional experience."
        self.assertFalse(answerer._decide_apply_strategy(job)["apply_decision"])
        self.assertEqual(job["decision_reason"], "experience requirement")

    def test_router_key_isolation(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            key = "sk-or-fake"
            cfg = {"openrouter_api_key": key, "deepseek_api_key": "sk-fake"}
            self.assertEqual(ConfigValidator.model_key("openrouter", cfg), key)
            os.environ["OPENROUTER_API_KEY"] = "sk-or-env"
            self.assertEqual(ConfigValidator.model_key("openrouter", cfg), "sk-or-env")
            os.environ.pop("OPENROUTER_API_KEY")
            for provider in ("deepseek", "xai"):
                with self.assertRaises(ConfigError):
                    ConfigValidator.model_key(provider, {provider + "_api_key": key})
            for invalid in ({}, {"deepseek_api_key": "sk-fake"}, {"openrouter_api_key": "sk-fake"}):
                with self.assertRaises(ConfigError):
                    ConfigValidator.model_key("openrouter", invalid)

    def test_openrouter_cost_controls(self) -> None:
        from src.utils.llm_providers import create_llm

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(str(request.url), "https://openrouter.ai/api/v1/chat/completions")
            data = json.loads(request.content)
            self.assertEqual(data["model"], "deepseek/deepseek-v4-flash-0731")
            self.assertEqual(data["reasoning"], {"effort": "none"})
            self.assertNotIn("thinking", data)
            self.assertEqual(data["provider"]["sort"], "price")
            self.assertEqual(data["provider"]["data_collection"], "deny")
            self.assertEqual(data["provider"]["max_price"], {"prompt": 0.06, "completion": 0.18, "request": 0})
            self.assertEqual(data.get("max_completion_tokens", data.get("max_tokens")), 64)
            return httpx.Response(200, json={
                "id": "mock", "object": "chat.completion", "created": 1, "model": data["model"],
                "usage": {"cost": 0.00001, "prompt_tokens": 12, "completion_tokens": 1, "total_tokens": 13},
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "8"},
                             "finish_reason": "stop"}]})

        from src.harness.router import Budget
        with tempfile.TemporaryDirectory() as folder, httpx.Client(transport=httpx.MockTransport(handler)) as client:
            budget = Budget(Path(folder) / "test.sqlite3")
            llm = create_llm("openrouter", api_key="sk-or-fake", http_client=client)
            self.assertEqual(llm.max_retries, 0)
            with patch("src.harness.legacy_budget.Budget", return_value=budget):
                self.assertEqual(llm.invoke("Test").content, "8")
            self.assertEqual(budget.report()["charged_usd"], 0.00001)
        for model in ("qwen/qwen4-35b-a3b", "qwen/qwen3.7-flash"):
            llm = create_llm("openrouter", api_key="sk-or-test", model=model)
            self.assertEqual(llm.model_name, model)
            self.assertEqual(llm.extra_body["provider"]["max_price"]["prompt"], 0.03)
