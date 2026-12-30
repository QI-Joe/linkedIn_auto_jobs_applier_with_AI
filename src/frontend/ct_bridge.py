"""CTgoodjobs 浏览器扩展的本机桥接。只解析传入的页面，不按请求下载任何资源。"""
import argparse
import base64
from contextlib import closing
from datetime import datetime
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
from threading import Lock
from urllib.parse import parse_qs, urljoin, urlsplit

from lxml.html import HtmlElement

from src.frontend import ctgoodjobs as ct
from src.frontend.catalog import checked_detail, parse
from src.frontend.ct_selection import HK, _recent, duplicate_reason, select
from src.panel.models import Screen
from src.panel.resumes import resume_source
from src.preparation.history import DEFAULT_HISTORY, JobHistory
from src.utils.job import Job


ADDRESS = ("127.0.0.1", 8766)
SITE = "ctgoodjobs"
ROOT = Path("log/ctgoodjobs")
EXTENSION = Path(__file__).with_name("ct_extension")
MAX_BYTES = 2 * 1024 * 1024
APPLIED = re.compile(r"^(?:(?:already )?applied(?: on .*)?|已申[請请]|已投[遞递])$", re.I)
RECEIPT = re.compile(
    r"your application has been (?:successfully )?(?:sent|submitted)"
    r"|application (?:sent|submitted) successfully|申請已成功(?:提交|送出)", re.I,
)


class Reject(ValueError):
    """明确可返回扩展的错误，不回传底层库、模型或凭据的异常正文。"""


def require(condition: object, reason: str) -> None:
    if not condition:
        raise Reject(reason)


def applied(root: HtmlElement) -> bool:
    for node in root.iter():
        if isinstance(node.tag, str) and ct._visible(node):
            if any(APPLIED.fullmatch((text or "").strip()) for text in
                   (node.text, node.get("aria-label"), node.get("title"))):
                return True
    return False


def apply_url(url: str, job_id: str) -> bool:
    if not isinstance(url, str) or not ct.accepts(url):
        return False
    p = urlsplit(url)
    return (p.netloc == ct.APPLY_HOST and not p.fragment
            and p.query == "m_jobid=" + job_id)


def recent(row: dict) -> bool:
    return _recent(row.get("posted", ""), datetime.now(HK))


def cards_from(data: dict) -> dict[str, dict]:
    keyword, url = data["keyword"], data["url"]
    require(isinstance(keyword, str) and 0 < len(keyword) <= 80, "关键词无效")
    p = urlsplit(url)
    query = parse_qs(p.query, keep_blank_values=True)
    require(p._replace(query="").geturl() == ct.search_url(keyword)
            and query.get("post_date") == ["3"] and set(query) <= {"post_date", "page"}
            and len(query.get("page", [])) <= 1 and re.fullmatch(r"[1-9]\d{0,3}", query.get("page", ["1"])[0]),
            "需要核对 CTgoodjobs 最近七天搜索链接")
    page, root = parse(SITE, url, data["html"])
    require(root.xpath("//*[@id='job-list-pv']") and page["stage"] in ("search", "empty"),
            "无法识别 CTgoodjobs 列表")
    # 提取已投递标记时限定在该卡片内，避免把 Applied AI Engineer 当成已投递。
    excluded = set()
    for anchor in root.xpath("//*[@id='job-list-pv']//a[contains(@class,'jc-position') and @href]"):
        match = ct.JOB.fullmatch(urlsplit(anchor.get("href")).path)
        if match and applied(ct._card(anchor)):
            excluded.add(match[1])
    result = {}
    for row in page["jobs"]:
        try:
            checked_detail(SITE, row)
        except ValueError:
            continue
        if row["id"] not in excluded and recent(row) and not duplicate_reason(row):
            result[row["id"]] = {k: row[k] for k in ("id", "title", "company", "url", "posted")}
    return result


def detail_from(card: dict, data: dict) -> dict:
    url, target = data["url"], data["apply_url"]
    require(url == card["url"] and apply_url(target, card["id"]), "申请地址与职位不一致")
    page, root = parse(SITE, url, data["html"])
    require(page["stage"] == "detail" and len(page["jobs"]) == 1, "无法核对详情")
    buttons = root.xpath("//a[contains(@class,'act-apply') or contains(@class,'btn--apply')]")
    links = {urljoin(url, b.get("href", "")) for b in buttons if ct._visible(b)}
    require(not applied(root) and links == {target}, "职位已申请或申请入口不唯一")
    return page["jobs"][0]


def controls_only(controls: list) -> list:
    require(isinstance(controls, list) and len(controls) <= 250, "控件数无效")
    clean = []
    keys = {"tag", "type", "name", "id", "class", "className", "label", "text", "role", "required",
            "checked", "disabled", "visible", "accept", "multiple", "placeholder", "ariaLabel"}
    for item in controls:
        require(isinstance(item, (dict, list)), "控件格式无效")
        row = item.items() if isinstance(item, dict) else enumerate(item[:12])
        entry = {}
        for key, value in row:
            if isinstance(key, str) and key not in keys:
                continue
            if isinstance(value, str):
                value = "[redacted]" if re.search(r"@|https?://|\d{8,}", value) else value[:160]
            if isinstance(value, (str, bool)):
                entry[key] = value
        clean.append(entry)
    return clean


class Bridge:
    def __init__(self, batch: str, target: int, submit: bool, screen: Screen) -> None:
        require(isinstance(batch, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", batch), "批次名无效")
        require(type(target) is int and 1 <= target <= 10, "单批目标为 1 到 10")
        self.batch = batch
        self.target = target
        self.submit = submit
        self.screen = screen
        self.history = JobHistory(DEFAULT_HISTORY)
        self.lock = Lock()
        self.cards: dict[str, dict] = {}
        self.current: dict = {}
        ROOT.mkdir(parents=True, exist_ok=True)
        self.log = ROOT / (batch + ".jsonl")

    def record(self, action: str, job_id: str, **fields: object) -> None:
        row = dict(time=datetime.now(HK).isoformat(), action=action, id=job_id, **fields)
        with self.log.open("a", encoding="utf8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    def counts(self) -> tuple[int, list[str]]:
        # 重启后从共用数据库恢复已投数。任何未核实 CT 回执都阻止新申请。
        sent = 0
        pending = []
        with closing(self.history.connect()) as db:
            rows = db.execute("""SELECT a.status,a.job_id,j.data FROM attempts AS a
                                 LEFT JOIN jobs AS j USING(platform,job_id) WHERE a.platform=?""", (SITE,))
            for status, job_id, raw in rows:
                if status == "UNKNOWN":
                    pending.append(job_id)
                elif json.loads(raw)["platform_specific_data"].get("ct_batch") == self.batch:
                    sent += 1
        return sent, pending

    def handle(self, data: dict) -> dict:
        with self.lock:
            try:
                return self.command(data)
            except Reject as exc:
                reason = str(exc)
            except Exception as exc:
                reason = "本地服务处理失败 " + type(exc).__name__
            if data.get("action") in {"list", "detail", "inspect", "resume", "reserve", "success"}:
                self.record("reject", str(data.get("id",""))[:16], step=data["action"], reason=reason[:180])
            return dict(ok=False, reason=reason)

    def command(self, data: dict) -> dict:
        action = data["action"]
        job_id = data.get("id", "")
        require(isinstance(job_id, str) and re.fullmatch(r"[0-9]{0,16}", job_id), "职位编号无效")
        sent, pending = self.counts()
        if action == "status":
            return dict(ok=True, target=self.target, sent=sent, unknown=bool(pending), submit=self.submit)
        if action == "note":
            text = data["reason"]
            require(isinstance(text, str), "说明无效")
            self.record("note", job_id, reason=re.sub(r"\S*(?:https?://|@)\S*", "[redacted]", text[:240]))
            return dict(ok=True)
        if action == "success":
            return self.confirm(data, sent, pending)
        require(not pending and sent < self.target, "存在未核实的回执或已达目标")
        if action == "list":
            self.cards = {}
            self.current = {}
            self.cards = cards_from(data)
            self.record("list", "", count=len(self.cards), keyword=data["keyword"])
            return dict(ok=True, cards=list(self.cards.values()))
        if action == "detail":
            self.current = {}
            require(job_id in self.cards, "职位不在最新列表")
            card = self.cards[job_id]
            detail = detail_from(card, data)
            choice, reason = select(card, detail, self.screen)
            self.record("detail", job_id, title=detail["title"], company=detail["company"],
                        posted=card["posted"], choice=choice, reason=reason)
            require(choice in {"AI", "Agent", "Software"}, reason)
            self.current = dict(detail=detail, choice=choice, target=data["apply_url"],
                                inspected=False, resume=False)
            return dict(ok=True, choice=choice, apply_url=data["apply_url"])

        item = self.current
        require(item and job_id == item["detail"]["id"] and data["url"] == item["target"]
                and apply_url(data["url"], job_id), "请先匹配职位和申请地址")
        if action == "inspect":
            self.record(action, job_id, controls=controls_only(data["controls"]))
            item["inspected"] = True
            return dict(ok=True)
        require(self.submit and item["inspected"], "未开启投递或未核实表单")
        if action == "resume":
            path = resume_source(item["choice"])
            pdf = base64.b64encode(path.read_bytes()).decode("ascii")
            self.record(action, job_id, choice=item["choice"])
            item["resume"] = True
            return dict(ok=True, filename=path.name, base64=pdf)
        require(action == "reserve" and item["resume"], "请先核对材料")
        return self.reserve(item)

    def reserve(self, item: dict) -> dict:
        detail = item["detail"]
        job_id = detail["id"]
        card = self.cards[job_id]
        require(recent(card) and (not detail.get("posted") or recent(detail)), "发布日期待核对")
        if duplicate := duplicate_reason(detail):
            raise Reject(duplicate)
        job = Job(detail["title"], detail["company"], detail["location"], detail["url"], SITE,
                  platform=SITE, description=detail["description"], date_posted=detail["posted"] or card["posted"],
                  platform_specific_data=dict(job_id=job_id, apply_url=item["target"],
                                              ct_batch=self.batch, resume_version=item["choice"]))
        self.history.save([job], "browser-detail")
        require(self.history.reserve(SITE, job_id, 50), "无法预留本次提交名额")
        item["reserved"] = True
        self.record("reserve", job_id, title=job.title, company=job.company, choice=item["choice"])
        return dict(ok=True)

    def confirm(self, data: dict, sent: int, pending: list[str]) -> dict:
        job_id = data["id"]
        require(self.submit and pending == [job_id] and self.current.get("reserved")
                and self.current["detail"]["id"] == job_id, "本批次没有对应的在途申请")
        url = data["url"]
        p = urlsplit(url)
        # 同页回执或同站提交后的确认页。若出现职位编号则必须唯一且完全一致。
        query = parse_qs(p.query, keep_blank_values=True)
        require(p.scheme == "https" and p.netloc == ct.APPLY_HOST and not p.fragment
                and re.fullmatch(r"/ctjob/apply/[a-z0-9_-]+\.asp", p.path, re.I)
                and all(v == [job_id] for k, v in query.items() if k.lower() in {"m_jobid", "jobid", "job_id"})
                and (p.path.lower() != ct.APPLY_PATH or url == self.current["target"]), "回执地址待核对")
        receipt = data["receipt"]
        require(isinstance(receipt, str) and RECEIPT.fullmatch(receipt.strip().rstrip(".!。！")), "申请回执待核对")
        self.history.resolve(SITE, job_id, True)
        detail = self.current["detail"]
        self.current = {}
        self.record("success", job_id, title=detail["title"], company=detail["company"],
                    receipt=receipt, sent=sent + 1)
        return dict(ok=True, sent=sent + 1)


def authorized(headers: Message, key: str) -> bool:
    for name in ("Host", "Origin", "X-CT-Key", "Content-Type", "Content-Length"):
        if len(headers.get_all(name, [])) != 1:
            return False
    token = headers["X-CT-Key"]
    return (headers["Host"] == "127.0.0.1:8766"
            and bool(re.fullmatch(r"chrome-extension://[a-p]{32}", headers["Origin"]))
            and token.isascii() and secrets.compare_digest(token, key)
            and headers.get_content_type() == "application/json"
            and "Transfer-Encoding" not in headers and "Content-Encoding" not in headers)


class Handler(BaseHTTPRequestHandler):
    timeout = 12

    def log_message(self, format: str, *args: object) -> None:
        pass  # 不记录 URL、请求体、密钥或浏览器标识。

    def reply(self, data: dict, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=True).encode("utf8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        if self.path != "/ct" or not authorized(self.headers, self.server.key):
            self.reply(dict(ok=False, reason="请求未授权"), 403)
            return
        length = self.headers["Content-Length"]
        if not re.fullmatch(r"[0-9]{1,7}", length) or not 1 <= int(length) <= MAX_BYTES:
            self.reply(dict(ok=False, reason="请求大小无效"), 413)
            return
        try:
            raw = self.rfile.read(int(length))
            data = json.loads(raw.decode("utf8"))
            if not isinstance(data, dict) or len(raw) != int(length):
                raise ValueError
        except (ValueError, RecursionError):
            self.reply(dict(ok=False, reason="无效请求"), 400)
            return
        self.reply(self.server.bridge.handle(data))


def install_extension(key: str, destination: Path = Path("log/ct-extension")) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    require(not destination.is_symlink(), "请使用独立扩展目录")
    for name in ("manifest.json", "worker.js", "content.js", "bridge-key.js"):
        target = destination / name
        require(not target.is_symlink(), "扩展文件不能是链接")
        contents = (f"const CT_KEY = '{key}';\n".encode("ascii") if name == "bridge-key.js"
                    else (EXTENSION / name).read_bytes())
        target.write_bytes(contents)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--target", type=int, required=True)
    parser.add_argument("--submit", action="store_true")
    args = parser.parse_args()
    with ThreadingHTTPServer(ADDRESS, Handler) as server:
        server.bridge = Bridge(args.batch, args.target, args.submit, Screen("deepseek"))
        server.key = secrets.token_urlsafe(32)
        install_extension(server.key)
        print("CTgoodjobs 桥接就绪", args.batch, server.bridge.handle({"action": "status"}), flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
