"""只用合成页面验证 CTgoodjobs 公开搜索、详情及表单状态。"""
from unittest import TestCase

from lxml import html

from src.frontend import ctgoodjobs as ct


BASE = "https://jobs.ctgoodjobs.hk"
SEARCH = BASE + "/jobs/python-jobs"
DETAIL = BASE + "/job/01234567/software-engineer"


def parse(markup: str, url: str = SEARCH) -> dict:
    return ct.parse_page(html.document_fromstring(markup), url)


class CTgoodjobsFrontendTests(TestCase):
    def test_search_and_origin(self) -> None:
        self.assertEqual(ct.search_url("  Python  "), SEARCH)
        self.assertEqual(ct.search_url("AI  Engineer"), BASE + "/jobs/ai-engineer-jobs")
        self.assertTrue(ct.accepts(ct.search_url("C++ 中文")))
        for url in ("https://jobs.ctgoodjobs.hk.evil.test", "http://jobs.ctgoodjobs.hk",
                    BASE + "@example.org", BASE + ":8888", "https://[invalid", "//jobs.ctgoodjobs.hk"):
            self.assertFalse(ct.accepts(url))
        for keyword in ("", "   ", "../"):
            with self.assertRaises(ValueError):
                ct.search_url(keyword)
        with self.assertRaises(ValueError):
            ct.search_url("Python", 0)

    def test_cards_dedup_and_navigation(self) -> None:
        result = parse("""
            <section><h1>2 Jobs Matched containing python</h1>
            <article><a href="/job/01234567/software-engineer?ref=xx"><img></a>
            <h2><a href="/job/01234567/software-engineer">Software <b>Engineer</b></a></h2>
            <span class="company-name">Example</span><div class="location">Kowloon</div></article>
            <article><a href="/job/12345678/ml-engineer">ML Engineer</a></article>
            <a href="/job/mock-interview/11111111">Practice</a>
            <a href="https://outside.invalid/job/22222222/test">External</a>
            <a rel="next" href="?page=2">Next</a></section>
            <aside><input type="password">Login</aside>""")
        self.assertEqual(result["stage"], "search")
        self.assertEqual([row["id"] for row in result["jobs"]], ["01234567", "12345678"])
        first = result["jobs"][0]
        self.assertEqual((first["title"], first["company"], first["location"], first["url"]),
                         ("Software Engineer", "Example", "Kowloon", DETAIL))
        self.assertEqual(result["next_url"], SEARCH + "?page=2")

    def test_no_navigation_from_unrelated_links(self) -> None:
        for href in ("https://other.org", "/job/12345678/test", "/jobs/accounting-jobs?page=2",
                     "javascript:void(0)", "#", "/jobs/python-jobs?apply=1"):
            with self.subTest(href=href):
                self.assertEqual(parse(f'<a href="{href}" rel="next">Next</a>')["next_url"], "")

    def test_detail_excludes_recommendations_and_alert_login(self) -> None:
        result = parse("""
            <article><h1>Software Engineer</h1>
            <div class="company-name">Example</div>
            <div class="job-description">Build Python tools.</div>
            <button>Apply Now</button></article>
            <div class="related"><a href="/job/12345678/unrelated">Other job</a></div>
            <form>Login <input type="password"></form>""", DETAIL)
        self.assertEqual(result["stage"], "detail")
        self.assertEqual(len(result["jobs"]), 1)
        self.assertEqual(result["jobs"][0]["description"], "Build Python tools.")
        self.assertEqual(result["jobs"][0]["id"], "01234567")

    def test_structured_data_is_scoped_to_job(self) -> None:
        result = parse("""
            <script type="application/ld+json">broken</script>
            <script type="application/ld+json">{"@graph":[
            {"@type":"JobPosting","title":"Other","url":"/job/99999999/unrelated"},
            {"@type":"JobPosting","title":"Engineer","url":"/job/01234567/software-engineer",
             "description":"<p>Write code</p><p>Test it</p>",
             "hiringOrganization":{"name":"Example"},
             "jobLocation":[{"address":{"addressLocality":"Hong Kong"}}]}]}</script>""", DETAIL)
        self.assertEqual(result["stage"], "detail")
        job = result["jobs"][0]
        self.assertEqual((job["title"], job["company"], job["location"]), ("Engineer", "Example", "Hong Kong"))
        self.assertEqual(job["description"], "Write code Test it")

    def test_state_and_boundaries(self) -> None:
        for stage, markup in (
            ("apply", '<form><input type=file><button>Apply Now</button></form>'),
            ("review", '<h1>Review Application</h1><button>Submit application</button>'),
            ("expired", '<h1>This job has expired</h1>'),
            ("login", '<div role=dialog><input type=password><button>Login</button></div>'),
            ("blocked", '<title>Just a moment...</title><form id=challenge-form></form>'),
            ("blocked", '<title>请稍候…</title><div>正在进行安全验证</div>'),
            ("blocked", '<title>請稍候…</title><div>正在進行安全驗證</div>'),
            ("unknown", '<title>请稍候…</title><div>Loading...</div>'),
            ("unknown", '<div>Loading...</div>'),
        ):
            with self.subTest(stage=stage):
                self.assertEqual(parse(markup, DETAIL)["stage"], stage)
        self.assertEqual(parse('<h1>Job</h1><form hidden><input type=file></form>', DETAIL)["stage"], "detail")
        self.assertEqual(parse("<h1>Job</h1>", "https://example.org/")["stage"], "unknown")

    def test_search_with_detail_panel(self) -> None:
        # 公开页结构精简样本。页面底部还有非本次搜索的推荐职位。
        markup = """
          <div id="job-list-pv"><div>
          <div class="job-card active">
          <div class="jc-header"><span><a class="jc-company" href="/company/example">Demo Ltd</a></span></div>
          <div class="jc-title">
          <div class="line-clamp-2 jc-line-clamp">
          <a class="jc-position" href="/job/01234567/software-engineer"><h2><strong>Software</strong> Engineer</h2></a>
          </div></div>
          <div class="jc-highlight"><ul><li>Develop systems.</li><li>Hybrid work.</li></ul></div>
          <div class="row jc-info"><div class="col-12">Kowloon</div></div>
          <div class="row jc-info"><div class="col-6">2 years</div><div class="col-6">Negotiable</div></div>
          <div class="jc-other"><div>1d ago</div><button>Save</button></div>
          </div></div></div>
          <div id="jd-content"><h2 class="jd__job-title">Software Engineer</h2>
          <a class="jd__comp">Demo Ltd</a>
          <a class="action-btn" href="/job/01234567/software-engineer">New Tab</a>
          <div id="jd__desc"><div class="jd__sec jd__desc">Develop software.</div>
          <div class="jd__cta">Quick apply</div><div class="jd__share">Share</div></div>
          <a class="btn--apply act-apply"
             href="https://www.ctgoodjobs.hk/ctjob/apply/jobApply.asp?m_jobid=01234567">Apply Now</a></div>
          <a class="iconBtn" aria-label="Go to next page" href="?page=2"></a>
          <a href="/job/99999999/recommendation">Recommendation</a>"""
        result = parse(markup)
        self.assertEqual(len(result["jobs"]), 1)
        self.assertEqual(result["jobs"][0]["description"], "Develop software.")
        self.assertEqual(result["jobs"][0]["company"], "Demo Ltd")
        self.assertEqual(result["jobs"][0]["location"], "Kowloon")
        self.assertEqual(result["jobs"][0]["posted"], "1d ago")
        self.assertEqual(result["jobs"][0]["experience"], "2 years")
        self.assertEqual(result["jobs"][0]["salary"], "Negotiable")
        self.assertEqual(result["jobs"][0]["highlights"], ["Develop systems.", "Hybrid work."])
        self.assertEqual(result["jobs"][0]["apply_method"], "ctgoodjobs")
        self.assertEqual(result["next_url"], ct.search_url("Python", 2))
        stale = markup.replace("01234567", "98765432", 1)
        self.assertFalse(parse(stale)["jobs"][0]["description"])
        changed = markup.replace("m_jobid=01234567", "m_jobid=99999999")
        self.assertFalse(parse(changed)["jobs"][0]["description"])
        other = markup.replace('class="jd__comp">Demo Ltd', 'class="jd__comp">Other Ltd')
        self.assertFalse(parse(other)["jobs"][0]["description"])

    def test_application_host_is_limited_to_application_page(self) -> None:
        url = "https://www.ctgoodjobs.hk/ctjob/apply/jobApply.asp?m_jobid=01234567"
        self.assertTrue(ct.accepts(url))
        self.assertFalse(ct.accepts("https://www.ctgoodjobs.hk/other"))
        self.assertEqual(parse("<h1>Apply Now</h1>", url)["stage"], "apply")
        self.assertEqual(parse("<form><input type=password></form>", url)["stage"], "login")
