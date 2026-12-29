"""Indeed 香港离线 DOM 样例，不连接网站或使用个人资料。"""
import unittest
from urllib.parse import parse_qs, urlsplit

from lxml.html import document_fromstring

from src.frontend.indeed import accepts, parse_page, search_url


SEARCH = "https://hk.indeed.com/jobs?l=Hong+Kong&q=AI+engineer"
DETAIL = "https://hk.indeed.com/viewjob?jk=0123456789abcdef"
APPLY = "https://smartapply.indeed.com/beta/indeedapply/form/questions"
CARDS = """
<ul><li><div class="job_seen_beacon">
  <h2><a class="jcs-JobTitle" data-jk="0123456789abcdef" href="/rc/clk?jk=0123456789abcdef&amp;sid=private">
  <span title="AI engineer">AI engineer</span></a></h2>
  <span data-testid="company-name">Example</span>
  <div data-testid="text-location">Kowloon</div>
  <div class="job-snippet">Models</div>
  <a href="/viewjob?jk=0123456789abcdef">Duplicate</a>
</div></li>
<li><h3><a href="/viewjob?jk=abc123def4567890">Python developer</a></h3>
  <span class="companyName">Other</span>
  <div class="companyLocation">Central</div></li></ul>
<a data-testid="pagination-page-next" href="/jobs?l=Hong+Kong&amp;q=AI+engineer&amp;start=15">Next</a>
"""
POSTING = """
<h1 class="jobsearch-JobInfoHeader-title">AI engineer</h1>
<div data-testid="inlineHeader-companyName"><a>Example</a></div>
<div id="jobLocationText">Kowloon</div>
<div id="jobDescriptionText"><p>Build</p><p>models</p></div>
<button id="indeedApplyButton">Apply now</button>
"""


def parse(doc: str, url: str = SEARCH) -> dict:
    return parse_page(document_fromstring(doc), url)


class IndeedFrontendTests(unittest.TestCase):
    def test_keywords(self) -> None:
        url = search_url(" C++ AI & 人工智能 ", 3)
        self.assertTrue(accepts(url))
        self.assertEqual(parse_qs(urlsplit(url).query),
                         dict(q=["C++ AI & 人工智能"], l=["Hong Kong"], start=["20"]))
        self.assertNotIn("start=", search_url("AI engineer"))
        for keyword, page in [(" ", 1), ("developer", 0), ("Python", True)]:
            with self.assertRaises(ValueError):
                search_url(keyword, page)

    def test_hosts(self) -> None:
        for url in ["http://hk.indeed.com/", "https://hk.indeed.com.evil.test/jobs",
                    "https://u@hk.indeed.com/jobs", "https://evil.test@hk.indeed.com/",
                    "https://hk.indeed.com:4040/", "https://[malformed", "https://hk.indeed.com\\@evil.test/"]:
            self.assertFalse(accepts(url))
            self.assertEqual(parse(POSTING, url)["stage"], "unknown")

    def test_search_cards_dedupe_and_site_offset(self) -> None:
        result = parse(CARDS)
        self.assertEqual(result["stage"], "search")
        self.assertEqual(len(result["jobs"]), 2)
        ai, python = result["jobs"]
        self.assertEqual(ai["url"], DETAIL)
        self.assertEqual((ai["company"], ai["location"], ai["description"]), ("Example", "Kowloon", "Models"))
        self.assertEqual((python["title"], python["company"]), ("Python developer", "Other"))
        self.assertEqual(result["next_url"], SEARCH + "&start=15")

    def test_discard_bad_links(self) -> None:
        for href in ["/jobs?l=Hong+Kong&amp;q=AI+engineer&amp;start=0", "/jobs?q=developer&amp;start=10",
                     "https://evil.test/jobs?start=10", "https://[", "/applystart?start=10"]:
            self.assertEqual(parse(f'<a rel="next" href="{href}">next</a>')["next_url"], "")
        bad = """<li><a data-jk="0123456789abcdef" href="/viewjob?jk=1111111111111111">bad</a>
        <a href="https://evil.test/viewjob?jk=2222222222222222">foreign</a></li>"""
        self.assertEqual(parse(bad)["jobs"], [])

    def test_right_panel_matches_only_selected_job(self) -> None:
        for company, expected in [("Example", "Build models"), ("Mismatch", "Models")]:
            result = parse(CARDS + POSTING.replace("Example", company), SEARCH + "&vjk=0123456789abcdef")
            self.assertEqual(result["jobs"][0]["description"], expected)
            self.assertEqual(result["jobs"][1]["description"], "")

    def test_job_detail_and_apply_method(self) -> None:
        result = parse(POSTING, DETAIL)
        self.assertEqual(result["stage"], "detail")
        job = result["jobs"][0]
        self.assertEqual(job["description"], "Build models")
        self.assertEqual(job["apply_method"], "indeed")
        external = POSTING.replace('id="indeedApplyButton"', "").replace("Apply now", "Apply on company site")
        self.assertEqual(parse(external, DETAIL)["jobs"][0]["apply_method"], "external")
        self.assertEqual(parse(POSTING, DETAIL + "&jk=0123456789abcdef")["jobs"], [])

    def test_hidden_controls_and_embedded_code(self) -> None:
        doc = """<aside data-probe-hidden="true"><button>Apply on company site</button>
        <input type="password"></aside><div hidden id="ia-container"></div>"""
        posting = POSTING.replace("<p>models</p>", "<p>models</p><script>omit()</script>")
        job = parse(doc + posting, DETAIL)["jobs"][0]
        self.assertEqual(job["description"], "Build models")
        self.assertEqual(job["apply_method"], "indeed")
        self.assertEqual(parse("<div hidden>" + CARDS + "</div>")["jobs"], [])

    def test_gates(self) -> None:
        for doc, url, stage in [
            ("<title>Blocked - Indeed.com</title>", SEARCH, "blocked"),
            ("<h1>Just a moment...</h1>", DETAIL, "blocked"),
            ("<h1>This job has expired</h1>", DETAIL, "expired"),
            ("<h1>Sign in</h1>", "https://secure.indeed.com/auth", "login"),
            ('<input type="password">', SEARCH, "login"),
            ("<h1>Answer these questions from the employer</h1>", APPLY, "apply"),
            ("<button>Submit your application</button>", APPLY, "review"),
            ("<h1>Review your application</h1>", APPLY, "review"),
        ]:
            self.assertEqual(parse(doc, url), dict(stage=stage, jobs=[], next_url=""))


if __name__ == "__main__":
    unittest.main()
