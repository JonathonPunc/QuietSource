import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from quietsource.gui.backend import Api, _friendly
from quietsource.gui.render import render_report


class RenderSafetyTests(unittest.TestCase):
    def test_raw_html_and_scripts_escaped(self):
        out = render_report('Hi <script>alert(1)</script> <img src=x onerror=alert(2)>'
                            ' <iframe src="https://evil.example"></iframe>')
        self.assertNotIn("<script", out)
        self.assertNotIn("<img", out)
        self.assertNotIn("<iframe", out)
        self.assertIn("&lt;script&gt;", out)

    def test_links_become_inert(self):
        out = render_report("See [WHO](https://who.int/report?a=1&b=2) and ![x](https://t.example/p.png)")
        self.assertNotIn("<a ", out)
        self.assertNotIn("<img", out)
        self.assertIn('class="ext-link" data-href="https://who.int/report?a=1&amp;b=2"', out)

    def test_javascript_links_not_clickable(self):
        out = render_report("[click](javascript:alert(1))")
        self.assertNotIn("<a ", out)
        self.assertNotIn('href="javascript', out)

    def test_markdown_still_renders(self):
        out = render_report("# Title\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n**bold**")
        self.assertIn("<h1>Title</h1>", out)
        self.assertIn("<table>", out)
        self.assertIn("<strong>bold</strong>", out)


class ProgressTests(unittest.TestCase):
    def test_friendly_lines(self):
        self.assertEqual(_friendly("INFO:     [22:16:25] 🔍 Starting the research task"),
                         "🔍 Starting the research task")
        self.assertIsNone(_friendly("\x1b[32m## Conclusion\x1b[0m"))  # streamed report text
        self.assertEqual(_friendly("Saved (encrypted) as run ab12"), "Saved (encrypted) as run ab12")
        self.assertIsNone(_friendly("   "))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.api = Api(Path(tempfile.mkdtemp()) / "vault")

    def test_locked_until_unlocked(self):
        self.assertFalse(self.api.start_research({"question": "x"})["ok"])
        self.assertTrue(self.api.create_vault("long enough passphrase")["ok"])
        self.api.lock()
        self.assertFalse(self.api.unlock("wrong passphrase")["ok"])
        self.assertTrue(self.api.unlock("long enough passphrase")["ok"])

    def test_run_roundtrip(self):
        self.api.create_vault("long enough passphrase")
        rid = self.api._vault.save({"manifest": {"question": "q"}, "report": "# R\n[l](https://x.example)",
                                    "sources": [{"url": "https://x.example", "title": "X"}], "access": []})
        runs = self.api.list_runs()
        self.assertEqual(runs[0]["id"], rid)
        got = self.api.get_run(rid)
        self.assertIn("ext-link", got["report_html"])
        self.assertEqual(got["sources"][0]["title"], "X")

    def test_prefs_only_known_keys(self):
        with mock.patch("quietsource.gui.backend.PREFS", Path(tempfile.mkdtemp()) / "ui.json"):
            p = self.api.set_prefs({"theme": "light", "evil": "x"})
            self.assertEqual(p["theme"], "light")
            self.assertNotIn("evil", p)
            self.assertEqual(self.api.get_prefs()["theme"], "light")


if __name__ == "__main__":
    unittest.main()
