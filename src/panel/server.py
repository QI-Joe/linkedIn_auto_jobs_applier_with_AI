"""面板只绑定本机 IPv4，拒绝其他站点发起的任务指令。"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread

from src.panel.config import HOURS, MODELS
from src.panel.version import RUNNING, fingerprint
from src.panel.runner import Engine, Task
from src.panel.screening import THRESHOLDS

STATIC = Path(__file__).parent / "static"
FILES = {"/": ("index.html", "text/html"), "/panel.css": ("panel.css", "text/css"),
         "/panel.js": ("panel.js", "text/javascript")}


class Server(ThreadingHTTPServer):
    def __init__(self, engine: Engine, port: int) -> None:
        self.engine = engine
        super().__init__(("127.0.0.1", port), Handler)


class Handler(BaseHTTPRequestHandler):
    server: Server

    def log_message(self, format: str, *args: object) -> None:
        pass

    def reply(self, data: bytes, mime: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def output(self, payload: dict, status: int = 200) -> None:
        self.reply(json.dumps(payload, ensure_ascii=False).encode(), "application/json", status)

    def valid_host(self) -> bool:
        host = f"127.0.0.1:{self.server.server_port}"
        return self.headers.get("Host") == host and self.headers.get("Origin", "http://" + host) == "http://" + host

    def do_GET(self) -> None:
        if not self.valid_host():
            self.output({}, 403)
        elif self.path == "/favicon.ico":
            self.reply(b"", "image/x-icon", 204)
        elif self.path in FILES:
            name, mime = FILES[self.path]
            self.reply((STATIC / name).read_bytes(), mime)
        elif self.path == "/api/config":
            self.output(dict(build=RUNNING, hours=HOURS, thresholds=THRESHOLDS, models={k: m[2] for k, m in MODELS.items()}))
        elif self.path == "/api/status":
            self.output(self.server.engine.status())
        else:
            self.output({}, 404)

    def reject_post(self, status: int) -> None:
        # Windows 在未读完请求体时关闭连接可能发 RST，客户端收不到 403。
        # 仅丢弃有明确长度的小请求，不解析未授权数据。
        size = self.headers.get("Content-Length", "")
        if size.isascii() and size.isdigit() and len(size) <= 4 and 0 < int(size) <= 8192:
            self.connection.settimeout(2)
            try:
                self.rfile.read(int(size))
            except TimeoutError:
                return
        self.output({}, status)

    def do_POST(self) -> None:
        if (not self.valid_host() or self.headers.get("X-Panel") != "local"
                or self.headers.get_content_type() != "application/json"):
            self.reject_post(403)
            return
        if self.path not in ("/api/start", "/api/stop", "/api/resume", "/api/shutdown", "/api/preview"):
            self.reject_post(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192:
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("需要 JSON 对象")
            # 旧页面仍承诺逐份审批，必须刷新后再开启自动提交。
            if (self.path == "/api/start" and data.get("platform") == "linkedin"
                    and data.get("submit") is True and data.get("automaticSubmit") is not True):
                raise ValueError("LinkedIn 已改为整批自动提交，请刷新工作台再启动")
            if self.path == "/api/preview":
                if not self.headers.get("Origin"):
                    self.output({}, 403)
                else:
                    self.output(self.server.engine.preview(data))
                return
            if self.path in {"/api/start", "/api/resume"} and fingerprint() != RUNNING:
                raise ValueError("工作台代码已更新，请先停止旧任务，再运行 Start-Panel.cmd 并刷新页面")
            self.server.engine.command(self.path.rsplit("/", 1)[1], data)
        except (ValueError, RecursionError) as exc:
            self.output({"error": str(exc) if type(exc) is ValueError else "请求格式不正确"}, 400)
            return
        if self.path == "/api/shutdown":
            Thread(target=self.server.shutdown).start()
        self.output(self.server.engine.status())


def execute(task: Task) -> None:
    from src.panel.pipeline import cycle
    task.audit_path = Path("data_folder/screening") / f"{task.id}.jsonl"
    cycle(task)


def serve(args: list[str]) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    engine = Engine(execute)
    with Server(engine, parser.parse_args(args).port) as server:
        print(f"投递工作台 http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if engine.task:
                engine.task.stop()
                engine.task.thread.join()
