"""只通过本机 Resume Matcher 的命令行与只读 PDF 接口交互。"""
from base64 import b64decode
import json
import os
from pathlib import Path
import re
import subprocess

import requests

from src.harness.router import ROOT


class Matcher:
    def __init__(self, checkout: Path = ROOT.parent / "Resume-Matcher-hk") -> None:
        self.backend = checkout.resolve() / "apps/backend"
        self.python = self.backend / ".venv/Scripts/python.exe"
        if not self.python.is_file():
            raise FileNotFoundError("找不到 Resume Matcher 的独立 Python，请先配置 apps/backend/.venv")

    def call(self, tool: str, **fields: object) -> dict:
        if tool in ("check_facts", "print_letter"):
            arguments = [str(Path(__file__).with_name("matcher_bridge.py"))]
            payload = fields
        else:
            arguments = ["-m", "app.mcp_server.cli", tool, "-"]
            payload = fields
        # stdin 传输简历，避免命令行历史和进程列表出现个人资料。
        env = {k: v for k, v in os.environ.items() if not k.upper().endswith(("_KEY", "_TOKEN"))}
        env.update(LLM_PROVIDER="agent", FRONTEND_BASE_URL="http://127.0.0.1:3000",
                   PYTHONUTF8="1", LITELLM_LOCAL_MODEL_COST_MAP="True")
        command = [str(self.python), "-X", "utf8", *arguments]
        process = subprocess.run(command, cwd=self.backend, env=env, capture_output=True, timeout=150,
                                 input=json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        if process.returncode:
            raise RuntimeError(f"Resume Matcher {tool} 失败，返回码 {process.returncode}，未重试写入")
        result = json.loads(process.stdout)
        if not isinstance(result, dict):
            raise ValueError(f"Resume Matcher {tool} 返回格式错误")
        return result

    def tailor(self, master: str, job_id: str, data: dict, settings: dict) -> dict:
        # 上游默认把草稿记为 Applied。工作台仅以平台确认回执计数。
        report = self.call("tailor_and_verify", source_resume_id=master, job_id=job_id,
                           resume_data=data, print_settings=settings, max_pages=2, track_application=False)
        if report.get("saved") is not True:
            raise ValueError("Resume Matcher 拒绝保存，履历保护检查未通过")
        if report["resume"].get("application_id") or report["resume"].get("is_master") is not False:
            raise RuntimeError("意外的申请或主简历标记，停止")
        return report

    def pdf(self, resume_id: str, path: Path, settings: dict, *, letter: bool = False) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", resume_id):
            raise ValueError("Resume Matcher 返回无效的 ID")
        if letter:
            result = self.call("print_letter", resume_id=resume_id, horizontal=settings["horizontal"])
            content = b64decode(result["pdf"], validate=True)
            if not content.startswith(b"%PDF-"):
                raise ValueError("求职信导出格式错误")
            with path.open("xb") as file:
                file.write(content)
            return
        route = "pdf"
        url = f"http://127.0.0.1:8000/api/v1/resumes/{resume_id}/{route}"
        # 写作和排版共用本机数据库。回环请求不能走系统代理。
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(url, params=settings, timeout=(5, 100), allow_redirects=False)
        if response.status_code != 200 or not response.content.startswith(b"%PDF-"):
            raise RuntimeError(f"本机 {route} 导出失败（HTTP {response.status_code}）")
        with path.open("xb") as file:
            file.write(response.content)
