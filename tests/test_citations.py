import unittest

from quietsource import citations


class FitTests(unittest.TestCase):
    def test_small_context_untouched(self):
        ctx = ["short source text"] * 3
        out, info = citations.fit_context(ctx, 16384, 4000)
        self.assertEqual(out, ctx)
        self.assertFalse(info["trimmed"])

    def test_large_context_fits_and_keeps_every_source(self):
        ctx = [f"Source {i}: " + ("word " * 4000) for i in range(8)] + ["tiny source"]
        out, info = citations.fit_context(ctx, 16384, 4000)
        self.assertTrue(info["trimmed"])
        self.assertEqual(len(out), len(ctx))  # nothing dropped entirely
        self.assertEqual(out[-1], "tiny source")  # small pieces kept whole
        total = sum(citations.count_tokens(x) for x in out)
        self.assertLessEqual(total, info["budget_tokens"] + 200)
        for i in range(8):
            self.assertTrue(out[i].startswith(f"Source {i}:"))  # start of each kept

    def test_string_context(self):
        out, info = citations.fit_context("x " * 50000, 16384, 4000)
        self.assertIsInstance(out, str)
        self.assertTrue(info["trimmed"])


class CitationCheckTests(unittest.TestCase):
    def test_invented_links_flagged(self):
        report = ("Real ([WHO](https://www.who.int/report/)). Fake ([a](https://example.com/a)) "
                  "and ([b](https://example.com/b)).")
        r = citations.check(report, ["https://who.int/report", "https://other.org/x"])
        self.assertEqual((r["cited"], r["verified"]), (3, 1))
        self.assertEqual(r["unknown"], ["https://example.com/a", "https://example.com/b"])
        block = citations.warning_block(r)
        self.assertIn("unreliable", block)
        self.assertIn("https://example.com/a", block)

    def test_secondhand_separated_from_invented(self):
        report = "A https://read.org/a B https://mentioned.org/doc.pdf C https://nowhere.org/x"
        r = citations.check(report, ["https://read.org/a"],
                            ["This page cites https://mentioned.org/doc.pdf as evidence."])
        self.assertEqual(r["verified"], 1)
        self.assertEqual(r["secondhand"], ["https://mentioned.org/doc.pdf"])
        self.assertEqual(r["unknown"], ["https://nowhere.org/x"])
        block = citations.warning_block(r)
        self.assertIn("Possibly invented", block)
        self.assertIn("Second-hand citations", block)

    def test_all_verified_no_warning(self):
        r = citations.check("See https://a.org/x.", ["https://a.org/x/"])
        self.assertEqual(r["unknown"], [])
        self.assertEqual(citations.warning_block(r), "")

    def test_minor_problem_softer_warning(self):
        report = " ".join(f"https://ok.org/{i}" for i in range(9)) + " https://made.up/z"
        r = citations.check(report, [f"https://ok.org/{i}" for i in range(9)])
        self.assertIn("Possibly invented", citations.warning_block(r))


if __name__ == "__main__":
    unittest.main()
