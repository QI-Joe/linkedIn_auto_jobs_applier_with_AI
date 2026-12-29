"""面板只绑定本机 IPv4，拒绝其他站点发起的任务指令。"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread

from src.frontend.session import Explorer

from src.panel.config import HOURS, MODELS
from src.panel.version import RUNNING, fingerprint
from src.panel.runner import Engine, Task
from src.panel.screening import THRESHOLDS

STATIC = Path(__file__).parent / "static"
FILES = {"/": ("index.html", "text/html"), "/panel.css": ("panel.css", "text/css"),
         "/panel.js": ("panel.js", "text/javascript")}
FRONTEND = Path(__file__).parents[1] / "frontend" / "static"
PAGES = {"/frontend": ("index.html", "text/html"), "/frontend.css": ("frontend.css", "text/css"),
         "/frontend.js": ("frontend.js", "text/javascript")}


class Server(ThreadingHTTPServer):
    def __init__(self, engine: Engine, port: int) -> None:
        self.engine = engine
        self.explorer = Explorer()
        super().__init__(("127.0.0.1", port), Handler)

    def server_close(self) -> None:
        super().server_close()
        with self.explorer.lock:
            self.explorer.close()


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
        elif self.path in PAGES:
            name, mime = PAGES[self.path]
            self.reply((FRONTEND / name).read_bytes(), mime)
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
        if self.path not in ("/api/start", "/api/stop", "/api/resume", "/api/shutdown", "/api/preview",
                             "/api/decide", "/api/frontend"):
            self.reject_post(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192:
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("需要 JSON 对象")
            if self.path in {"/api/decide", "/api/frontend"} and not self.headers.get("Origin"):
                self.output({}, 403)
                return
            if self.path == "/api/frontend":
                explorer = self.server.explorer
                with explorer.lock:
                    if data.get("action") not in ("close", "plan"):
                        if self.server.engine.closing or self.server.engine.status()["state"] not in ("idle", "done", "stopped"):
                            raise ValueError("专用 Chrome 被投递任务占用，不能启动只读浏览")
                        if fingerprint() != RUNNING:
                            raise ValueError("代码已更新，请重新运行 Start-Panel.cmd")
                    result = explorer.command(data)
                self.output(result)
                return
            if self.path == "/api/preview":
                if not self.headers.get("Origin"):
                    self.output({}, 403)
                else:
                    self.output(self.server.engine.preview(data))
                return
            if self.path in {"/api/start", "/api/resume"} and fingerprint() != RUNNING:
                raise ValueError("工作台代码已更新，请先停止旧任务，再运行 Start-Panel.cmd 并刷新页面")
            action = self.path.rsplit("/", 1)[1]
            if action in ("start", "resume"):
                with self.server.explorer.lock:
                    if self.server.explorer.driver is not None:
                        raise ValueError("请先在职位浏览页关闭专用 Chrome")
                    self.server.engine.command(action, data)
            else:
                self.server.engine.command(action, data)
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
