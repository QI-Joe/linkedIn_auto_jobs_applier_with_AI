"""仅用虚构的页面片段检查控件发现、定位和隐私边界。"""
from unittest import TestCase

from lxml import html

from src.frontend.controls import inventory


class ControlInventoryTests(TestCase):
    def test_search_and_toolbar(self) -> None:
        root = html.fromstring("""
            <form>
              <label for="q">職位關鍵字</label><input type="search" id="q" value="private">
              <input name="l" placeholder="地區">
              <button><svg><title>搜尋</title></svg></button>
              <a href="/job/12345/engineer?token=private">Engineer</a>
              <a rel="next" href="?page=2"><img alt="More"></a>
              <div role="button" aria-label="Filters"></div>
              <div role="menu"><div role="menuitem">Save job</div></div>
              <button data-testid="shareJob" />
              <button>Unfamiliar action</button>
            </form>""")
        rows = inventory(root)
        self.assertEqual([r["action"] for r in rows], [
            "search", "location", "search", "detail", "next", "filter", "unknown", "save",
            "share", "unknown"])
        self.assertNotIn("private", repr(rows))
        self.assertEqual(rows[0]["label"], "職位關鍵字")
        self.assertEqual(rows[2]["label"], "搜尋")
        self.assertEqual(len({row["locator"] for row in rows}), len(rows))
        for row in rows:
            self.assertEqual(len(root.xpath(row["locator"])), 1)

    def test_resume_and_grouped_questions(self) -> None:
        rows = inventory(html.fromstring("""
            <div role="dialog" aria-labelledby="dialog-title">
              <h2 id="dialog-title">Quick Apply</h2>
              <fieldset><legend>Choose a CV</legend>
                <label><input type="radio" checked>Candidate Secret.pdf</label>
                <input type="file" aria-label="Upload CV" required>
              </fieldset>
              <div role="radiogroup" aria-labelledby="title">
                <p id="title">Have you used Python?</p>
                <div role="radio" aria-checked="false">Yes</div>
                <div role="radio" aria-checked="true">No</div>
              </div>
              <label>年資<select required><option>1 year</option>
                <optgroup disabled><option>2 years</option></optgroup>
              </select></label>
              <button>Submit application</button>
            </div>"""))
        self.assertEqual(rows[0]["label"], "Quick Apply")
        self.assertEqual(rows[1]["action"], "resume")
        self.assertEqual(rows[2]["action"], "upload")
        self.assertTrue(rows[2]["required"])
        self.assertEqual(rows[4]["question"], "Have you used Python?")
        self.assertEqual(rows[5]["label"], "No")
        self.assertEqual(rows[6]["label"], "年資")
        self.assertEqual(rows[6]["options"], ["1 year", "2 years"])
        self.assertTrue(rows[8]["disabled"])
        self.assertEqual(rows[9]["action"], "submit")
        self.assertNotIn("Secret", repr(rows))

    def test_no_form_values_account_names_or_tokens(self) -> None:
        rows = inventory(html.fromstring("""
            <form>
              <input type="hidden" value="secret" name="csrf">
              <input type="password" value="secret">
              <label>Answer<textarea>secret</textarea></label>
              <div role="textbox" contenteditable="true">secret</div>
              <button aria-label="secret@domain.test"></button>
              <a href="/account">Secret Name</a>
              <a href="?token=secret">https://site.test/?token=secret</a>
              <div onclick="save('secret')">Save</div>
              <a href="tel:28885555">+852 2888 5555</a>
              <input type="submit" value="立即申請">
            </form>"""))
        self.assertNotIn("secret", repr(rows).lower())
        self.assertNotIn("2888", repr(rows))
        self.assertEqual(rows[2]["label"], "Answer")
        self.assertEqual(rows[-1]["action"], "apply")

    def test_hidden_disabled_and_custom_elements(self) -> None:
        rows = inventory(html.fromstring("""
            <main>
              <fieldset disabled>
                <legend><button>Reset</button></legend><button>下一步</button>
              </fieldset>
              <div style="display: none !important"><a href="#">返回</a></div>
              <section hidden><span tabindex="0">Details</span></section>
              <span data-probe-click="true" data-probe-hidden="true">Close</span>
              <button aria-disabled="true" aria-label="Apply now"></button>
              <button disabled>Apply on company site</button>
              <div role="listbox"><span role="option">One</span></div>
            </main>"""))
        self.assertFalse(rows[0]["disabled"])
        self.assertTrue(rows[1]["disabled"])
        self.assertTrue(all(row["hidden"] for row in rows[2:5]))
        self.assertEqual(rows[4]["action"], "close")
        self.assertEqual(rows[5]["action"], "apply")
        self.assertTrue(rows[5]["disabled"])
        self.assertEqual(rows[6]["action"], "external_apply")
        self.assertEqual(rows[7]["options"], ["One"])

    def test_nested_private_values_and_collapsed_controls(self) -> None:
        rows = inventory(html.fromstring("""
            <main>
              <div aria-label="Account menu"><button>Secret Name</button></div>
              <input type="button" value="Secret Name">
              <input type="secret">
              <dialog><button>快速申請</button></dialog>
              <details><summary>More</summary><a href="/rc/clk?jk=secret">Developer</a></details>
            </main>"""))
        self.assertNotIn("secret", repr(rows).lower())
        self.assertEqual(rows[2]["kind"], "text")
        self.assertEqual(rows[4]["action"], "apply")
        self.assertTrue(rows[4]["hidden"])
        self.assertFalse(rows[5]["hidden"])
        self.assertTrue(rows[6]["hidden"])
        self.assertEqual(rows[6]["action"], "detail")
