"""不启动服务，不联网。模拟 Chrome 扩展请求，检查限额及回执。"""
import base64
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.frontend import ct_bridge as ct
from src.panel.models import Screen
from src.panel.screening import Decision


URL = "https://jobs.ctgoodjobs.hk/job/10378717/ai-engineer"
APPLY = "https://www.ctgoodjobs.hk/ctjob/apply/jobApply.asp?m_jobid=10378717"
LIST = dict(action="list", keyword="AI Engineer",
            url="https://jobs.ctgoodjobs.hk/jobs/ai-engineer-jobs?post_date=3", html="""
<div id="job-list-pv"><div class="job-card">
<a class="jc-position" href="/job/10378717/ai-engineer">Applied AI Engineer</a>
<a class="jc-company">Demo Limited</a><div class="jc-other"><div>6d ago</div></div></div></div>""")
DETAIL = dict(action="detail", id="10378717", url=URL, apply_url=APPLY, html=f"""
<section><h1>Applied AI Engineer</h1><a class="jd__comp">Demo Limited</a>
<div id="jd__desc"><div class="jd__desc">Develop neural networks.</div></div>
<a class="btn--apply act-apply" href="{APPLY}">Apply Now</a></section>""")
FORM = dict(id="10378717", url=APPLY)
SUCCESS = dict(**FORM, action="success", receipt="Your application has been successfully sent")
CONTROLS = [dict(tag="input", type="file", required=True, label="Resume", value="private")]


class BridgeTests(TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(ct, "ROOT", self.root))
        for target in ("src.frontend.ct_selection", "src.frontend.ct_bridge"):
            self.enterContext(patch(target + ".DEFAULT_HISTORY", self.root / "jobs.sqlite3"))
        self.screen = Mock(spec=Screen)
        self.screen.evaluate.return_value = Decision(7, "相关", "engineering")
        self.bridge = ct.Bridge("hk-test", 1, True, self.screen)
        self.call = self.bridge.handle
        pdf = self.root / "sample.pdf"
        pdf.write_bytes(b"%PDF-test")
        self.enterContext(patch.object(ct, "resume_source", return_value=pdf))
        self.enterContext(patch("src.frontend.ct_selection.select_resume", return_value=("AI", "已选版")))

    def prepare(self) -> None:
        result = self.call(LIST)
        self.assertEqual(result["cards"][0]["url"], URL)
        self.assertEqual(self.call(DETAIL), dict(ok=True, choice="AI", apply_url=APPLY))
        self.assertTrue(self.call(dict(**FORM, action="inspect", controls=CONTROLS))["ok"])
        pdf = self.call(dict(**FORM, action="resume"))
        self.assertEqual(base64.b64decode(pdf["base64"]), b"%PDF-test")

    def test_flow_persist_and_stop(self) -> None:
        self.prepare()
        self.assertTrue(self.call(dict(**FORM, action="reserve"))["ok"])
        self.assertTrue(self.call(dict(action="status"))["unknown"])
        self.assertFalse(self.call(LIST)["ok"])
        self.assertFalse(self.call(dict(SUCCESS, receipt="Not submitted"))["ok"])
        self.assertFalse(self.call(dict(SUCCESS, url=APPLY.replace("10378717", "9999")))["ok"])
        self.assertFalse(self.call(dict(SUCCESS, url="https://example.org/ctjob/apply/ok.asp"))["ok"])
        self.assertTrue(ct.Bridge("another", 1, True, self.screen).handle(dict(action="status"))["unknown"])
        self.assertEqual(self.call(SUCCESS), dict(ok=True, sent=1))
        self.assertFalse(self.call(SUCCESS)["ok"])
        restart = ct.Bridge("hk-test", 1, True, self.screen)
        self.assertEqual(restart.handle(dict(action="status"))["sent"], 1)
        self.assertFalse(restart.handle(LIST)["ok"])
        self.assertNotIn("private", self.bridge.log.read_text(encoding="utf8"))

    def test_no_simultaneous_submit(self) -> None:
        self.prepare()
        with ThreadPoolExecutor(max_workers=4) as workers:
            replies = list(workers.map(self.call, [dict(**FORM, action="reserve")] * 4))
        self.assertEqual(sum(row["ok"] for row in replies), 1)
        self.assertTrue(self.call(dict(SUCCESS, url=APPLY.replace("jobApply.asp", "result.asp")))["ok"])
        self.assertEqual(ct.Bridge("fresh", 10, True, self.screen).handle(LIST)["cards"], [])

    def test_mismatches(self) -> None:
        self.assertFalse(self.call(DETAIL)["ok"])
        self.assertFalse(self.call(dict(LIST, url=LIST["url"].replace("=3", "=1")))["ok"])
        for markup in (LIST["html"].replace("6d", "7d"), LIST["html"].replace("6d ago", "6d ago<b>Applied</b>")):
            self.assertEqual(self.call(dict(LIST, html=markup))["cards"], [])
        self.call(LIST)
        for target in (APPLY + "&m_jobid=10378717", APPLY.replace("10378717", "456"), "file:///x.pdf"):
            self.assertFalse(self.call(dict(DETAIL, apply_url=target))["ok"])
        self.assertFalse(self.call(dict(DETAIL, html=DETAIL["html"].replace("Apply Now", "Applied")))["ok"])
        self.screen.evaluate.assert_not_called()
        self.assertTrue(self.call(DETAIL)["ok"])
        self.assertFalse(self.call(dict(**FORM, action="resume"))["ok"])
        self.assertFalse(self.call(dict(**FORM, action="reserve"))["ok"])
        self.assertFalse(self.call(dict(**FORM, action="inspect", controls=123))["ok"])
        self.assertTrue(self.call(dict(**FORM, action="inspect", controls=CONTROLS))["ok"])
        self.assertFalse(self.call(dict(action="resume", id="10378717", url="file:///x.pdf"))["ok"])
        self.bridge.submit = False
        self.assertFalse(self.call(dict(**FORM, action="resume"))["ok"])
        self.assertFalse(self.call(dict(**FORM, action="reserve"))["ok"])

    def test_http_without_socket(self) -> None:
        handler = Mock()
        handler.server.key = "test-key"
        handler.path = "/ct"
        required = {"Host": "127.0.0.1:8766", "Origin": "chrome-extension://" + "b" * 32,
                    "X-CT-Key": "test-key", "Content-Length": "2", "Content-Type": "application/json"}
        for name, value in required.items():
            wrong = Message()
            for header, data in required.items():
                wrong[header] = data if name != header else value + ".other"
            handler.headers = wrong
            ct.Handler.do_POST(handler)
            self.assertEqual(handler.reply.call_args.args[1], 413 if name == "Content-Length" else 403)
        headers = Message()
        for name, value in required.items():
            headers[name] = value
        handler.headers = headers
        handler.rfile = BytesIO(b"{}")
        ct.Handler.do_POST(handler)
        handler.server.bridge.handle.assert_called_once_with({})
        headers["Host"] = "localhost"
        self.assertFalse(ct.authorized(headers, "test-key"))

    def test_install(self) -> None:
        with self.assertRaises(ct.Reject):
            ct.Bridge("../escape", 1, True, self.screen)
        with self.assertRaises(ct.Reject):
            ct.Bridge("test", 11, True, self.screen)
        folder = self.root / "ext"
        ct.install_extension("test-key", folder)
        self.assertEqual({p.name for p in folder.iterdir()},
                         {"manifest.json", "worker.js", "content.js", "bridge-key.js"})
        self.assertEqual((folder / "bridge-key.js").read_text().strip(), "const CT_KEY = 'test-key';")

    def test_ten_and_restart(self) -> None:
        bridge = ct.Bridge("ten", 10, True, self.screen)
        for index in range(10):
            def row(data: dict) -> dict:
                return {k: v.replace("10378717", str(10000000 + index)).replace("Demo Limited", f"Demo {index} Ltd")
                        for k, v in data.items()}

            self.assertEqual(len(bridge.handle(row(LIST))["cards"]), 1)
            self.assertTrue(bridge.handle(row(DETAIL))["ok"])
            self.assertTrue(bridge.handle(dict(row(FORM), action="inspect", controls=CONTROLS))["ok"])
            self.assertTrue(bridge.handle(dict(row(FORM), action="resume"))["ok"])
            self.assertTrue(bridge.handle(dict(row(FORM), action="reserve"))["ok"])
            self.assertEqual(bridge.handle(row(SUCCESS)), dict(ok=True, sent=index + 1))
            if index == 4:
                bridge = ct.Bridge("ten", 10, True, self.screen)
        self.assertFalse(bridge.handle(LIST)["ok"])
        self.assertEqual(bridge.handle(dict(action="status"))["sent"], 10)
