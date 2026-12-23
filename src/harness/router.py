"""只向 OpenRouter 发送显式构造的消息。SQLite 在调用前预留费用，断网也不会释放。"""
from contextlib import closing
from decimal import Decimal, ROUND_CEILING
import json
import os
from pathlib import Path
import sqlite3

import requests
import yaml

ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / "data_folder/harness/openrouter.sqlite3"
FLASH = "deepseek/deepseek-v4.1-flash-1214"
PRO = "deepseek/deepseek-v4-pro"
# 每百万输入、输出 token 的美元上限。只使用无固定请求费的文本模型。
PRICES = {FLASH: (0.2, 1), PRO: (1.5, 4)}
NANO = 10**9
LIMIT = 5 * NANO


def reservation(size: int, tokens: int, prompt: float, completion: float) -> int:
    if not 1 <= size <= 48000 or type(tokens) is not int or not 1 <= tokens <= 4096:
        raise ValueError("单次输入或输出超出工作流限制，请缩短材料")
    # 最坏按一字节一 token，另计对话模板及 20% 余量。
    return int(((size + 4096) * prompt + tokens * completion) * 1200)


def api_key(folder: Path = ROOT / "env") -> str:
    key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if key:
        return key
    choices = [folder / name for name in ("secrets.yaml", "secret.yaml") if (folder / name).is_file()]
    if len(choices) != 1:
        raise ValueError("env 下应只有一份 secrets.yaml 或 secret.yaml，或设置 OPENROUTER_API_KEY")
    try:
        settings = yaml.safe_load(choices[0].read_text(encoding="utf-8-sig"))
    except yaml.YAMLError:
        raise ValueError("密钥 YAML 格式错误") from None
    key = settings.get("openrouter_api_key") if isinstance(settings, dict) else None
    if not isinstance(key, str) or not key.strip():
        raise ValueError("缺少 openrouter_api_key")
    return key.strip()


class Budget:
    def __init__(self, path: Path = LEDGER) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS usage (
                id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
                stage TEXT, model TEXT, reserved INTEGER, actual INTEGER,
                input_tokens INTEGER, output_tokens INTEGER)""")

    def reserve(self, stage: str, model: str, amount: int) -> int:
        with closing(sqlite3.connect(self.path)) as db:
            # 获取写锁后再检查累计值，避免两个程序同时花掉最后的额度。
            db.execute("BEGIN IMMEDIATE")
            used = db.execute("SELECT COALESCE(SUM(COALESCE(actual, reserved)),0) FROM usage").fetchone()[0]
            if amount <= 0 or used + amount > LIMIT:
                raise ValueError("OpenRouter 累计预算不足，未发送请求")
            row = db.execute("INSERT INTO usage(stage,model,reserved) VALUES(?,?,?)", (stage, model, amount))
            db.commit()
            return int(row.lastrowid)

    def settle(self, row: int, usage: dict) -> None:
        cost = usage.get("cost")
        if type(cost) not in (float, int) or not 0 <= cost <= 100:
            raise ValueError("OpenRouter 未提供可核对的费用，保留预占")
        # 向上取整至十亿分之一美元，避免多次浮点加法低估消费。
        amount = int((Decimal(str(cost)) * NANO).to_integral_value(rounding=ROUND_CEILING))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute("SELECT reserved FROM usage WHERE id=? AND actual IS NULL", (row,)).fetchone()
            if not active:
                raise ValueError("找不到待核销的调用")
            db.execute("UPDATE usage SET actual=?,input_tokens=?,output_tokens=? WHERE id=?",
                       (amount, usage.get("prompt_tokens"), usage.get("completion_tokens"), row))
            db.commit()
            if amount > active[0]:
                raise ValueError("服务商返回金额超出预占，停止运行")

    def report(self) -> dict:
        with closing(sqlite3.connect(self.path)) as db:
            count, actual, pending, tokens = db.execute("""SELECT COUNT(*),SUM(actual),
                SUM(CASE WHEN actual IS NULL THEN reserved ELSE 0 END),
                SUM(input_tokens+output_tokens) FROM usage""").fetchone()
        return dict(requests=count, charged_usd=(actual or 0)/NANO, pending_usd=(pending or 0)/NANO,
                    tokens=tokens or 0, limit_usd=LIMIT/NANO)


class Router:
    def __init__(self, budget: Budget | None = None) -> None:
        self.budget = budget or Budget()
        self.key = api_key()

    def ask(self, stage: str, instruction: str, data: dict, *, model: str = FLASH,
            tokens: int = 1100) -> dict:
        prompt, completion = PRICES[model]
        body = json.dumps(data, ensure_ascii=False)
        size = len((instruction + body).encode("utf-8"))
        reserved = reservation(size, tokens, prompt, completion)
        payload = dict(model=model, temperature=0, max_tokens=tokens, stream=False,
                       messages=[dict(role="system", content=instruction), dict(role="user", content=body)],
                       response_format={"type": "json_object"}, reasoning={"effort": "none"},
                       provider={"data_collection": "deny", "max_price": {
                           "prompt": prompt, "completion": completion, "request": 0}})
        row = self.budget.reserve(stage, model, reserved)
        try:
            response = requests.post("https://openrouter.ai/api/v1/chat/completions",
                                     headers={"Authorization": "Bearer " + self.key}, json=payload,
                                     timeout=(10, 75), allow_redirects=False)
        except requests.RequestException:
            raise RuntimeError("OpenRouter 连接失败，已保留本次预算") from None
        if response.status_code != 200:
            raise RuntimeError(f"OpenRouter HTTP {response.status_code}，已保留本次预算")
        try:
            result = response.json()
        except ValueError:
            raise RuntimeError("OpenRouter 响应不可读，已保留本次预算") from None
        if not isinstance(result, dict) or not isinstance(result.get("usage"), dict):
            raise RuntimeError("OpenRouter 无用量数据，已保留本次预算")
        self.budget.settle(row, result["usage"])
        choices = result.get("choices")
        if not choices or choices[0].get("finish_reason") != "stop":
            raise ValueError("模型回答中断，不能作出决定")
        try:
            output = json.loads(choices[0]["message"]["content"])
        except (KeyError, ValueError, TypeError):
            raise ValueError("模型未提供 JSON 对象") from None
        if not isinstance(output, dict):
            raise ValueError("模型未提供 JSON 对象")
        return output
