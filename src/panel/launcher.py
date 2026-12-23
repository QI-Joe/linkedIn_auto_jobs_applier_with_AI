"""从项目虚拟环境启动本机工作台。这里只管理服务，不发起求职任务。"""
import argparse
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import subprocess
import sys
import time
import webbrowser

from src.panel.version import RUNNING

ROOT = Path(__file__).resolve().parents[2]
PORT = 8765
URL = f"http://127.0.0.1:{PORT}/"


def request(path: str, body: dict | None = None) -> dict:
    # 直接连接回环地址，避免系统代理转发本机管理请求。
    conn = HTTPConnection("127.0.0.1", PORT, timeout=3)
    try:
        if body is None:
            conn.request("GET", "/api/" + path)
        else:
            conn.request("POST", "/api/" + path, json.dumps(body),
                         {"Content-Type": "application/json", "X-Panel": "local"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"面板请求 {path} 失败（HTTP {response.status}），请检查端口或任务状态")
        data = json.loads(response.read())
        if not isinstance(data, dict):
            raise RuntimeError("本机端口返回了无法识别的数据")
        return data
    finally:
        conn.close()


def status() -> dict | None:
    try:
        config = request("config")
    except ConnectionRefusedError:
        return None
    if not {"jobsdb", "linkedin"}.issubset(config.get("hours") or {}) or "deepseek" not in config.get("models", {}):
        raise RuntimeError("8765 端口不是投递工作台，未操作其他服务")
    current = request("status")
    if "state" not in current:
        raise RuntimeError("无法确认工作台状态")
    current["outdated"] = config.get("build") != RUNNING
    return current


def restart_idle(current: dict) -> None:
    if current["state"] not in {"idle", "done", "stopped"}:
        raise RuntimeError("工作台还有任务，请先在面板停止，再重启服务")
    # 旧页面仍可能启动新任务，后端会再次核对 ID。
    try:
        request("shutdown", {"id": current.get("id")})
    except ConnectionResetError:
        # 旧服务可能先退出再发送响应。仍需等端口明确拒绝连接，不重复发送关闭请求。
        pass
    for _ in range(50):
        time.sleep(0.1)
        try:
            if status() is None:
                return
        except ConnectionResetError:
            continue
    raise RuntimeError("旧服务尚未退出，请稍后再试")


def start() -> None:
    directory = ROOT / "log"
    directory.mkdir(exist_ok=True)
    # 使用当前虚拟环境并独立于启动窗口运行。追加日志方便排查启动错误。
    with (directory / "panel.log").open("ab") as log:
        process = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-u", "main.py", "panel", "--port", str(PORT)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    for _ in range(100):
        time.sleep(0.1)
        if status() is not None:
            return
        if process.poll() is not None:
            break
    raise RuntimeError("工作台未能正常启动，请查看 log/panel.log")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restart", action="store_true", help="仅在无活动任务时重启服务")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--no-open", action="store_true", help="只启动服务（默认）")
    display.add_argument("--open", action="store_true", help="显式使用系统浏览器打开工作台")
    args = parser.parse_args()
    try:
        current = status()
        if current is not None and (args.restart or current.get("outdated")):
            if current.get("outdated"):
                print("工作台版本有变化，仅在无活动任务时重启。")
            restart_idle(current)
            current = None
        if current is None:
            start()
        print("投递工作台已就绪", URL, "版本", RUNNING)
        if args.open:
            webbrowser.open(URL)
        return 0
    except (OSError, HTTPException, ValueError, RuntimeError) as exc:
        print(f"工作台启动失败 · {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
