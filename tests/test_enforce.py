import sys
import unittest
from pathlib import Path

from quietsource.evidence import claims, enforce
from quietsource.gui.render import render_report

ROOT = Path(__file__).resolve().parent.parent

REP = """> **⚠ Possibly invented citations.** 1 of 4 links.
>
> - https://made.up/x

# Report

Counts reached 10,000 particles per litre ([WHO](https://who.int/a)). A study found effects ([Fake](https://made.up/x)). Bottled water had 3x counts ([EEA](https://eea.europa.eu/b)). Oxidative stress occurs at high doses ([WHO](https://who.int/a)). AI is a double-edged sword that shapes our world in many ways. The document says more ([doc](https://second.org/d)). Some findings were in another report ([WHO](https://who.int/a)).

| Type | Max |
|---|---|
| Tap water samples | 10,000 |

## References

Made up ref https://made.up/x

---

## Access notes

- https://made.up/x (HTTP_403)
"""
STATUS = {0: ("supported", True), 1: ("unsupported", False), 2: ("contradicted", True),
          3: ("unsupported", False), 4: ("unsupported", False), 5: ("supported", True),
          6: ("supported", False), 7: ("unsupported", False)}


def run():
    marked, cs = claims.extract(REP)
    res = [{"cid": c.cid, "text": c.text, "cited": c.cited, "status": STATUS[c.cid][0],
            "from_cited_source": STATUS[c.cid][1]} for c in cs]
    out, stats = enforce.apply(marked, {"unknown": ["https://made.up/x"],
                                        "secondhand": ["https://second.org/d"]}, res)
    return claims.strip_markers(out), stats, res


class EnforceTests(unittest.TestCase):
    def test_each_problem_marked_on_its_own_sentence(self):
        out, stats, _ = run()
        self.assertIn("(~~Fake~~ ⚠ *citation not found in any source*)", out)
        self.assertIn("Bottled water had 3x counts ([EEA](https://eea.europa.eu/b)). ⚠ *a source contradicts this*", out)
        self.assertIn("at high doses ([WHO](https://who.int/a)). ⚠ *no supporting passage in this source*", out)
        self.assertIn("in many ways. ⚠ *unsourced*", out)
        self.assertIn("*(second-hand: mentioned by a source, not read)*", out)
        self.assertIn("another report ([WHO](https://who.int/a)). *(evidence is in a different source)*", out)
        self.assertEqual(stats, {"struck": 2, "secondhand": 1, "no_span": 1, "contradicted": 1,
                                 "elsewhere": 1, "filler": 1, "commercial": 0})

    def test_reference_list_struck_but_banner_and_access_notes_untouched(self):
        out, _, _ = run()
        self.assertIn("Made up ref ~~https://made.up/x~~", out)
        self.assertTrue(out.startswith("> **⚠ Possibly invented citations.**"))
        self.assertIn("> - https://made.up/x\n", out)  # banner keeps the plain link
        self.assertIn("- https://made.up/x (HTTP_403)", out)  # access notes unchanged

    def test_specific_table_row_is_not_filler(self):
        out, _, res = run()
        self.assertNotIn("10,000 | ⚠", out)
        self.assertFalse(res[7].get("filler"))
        self.assertTrue(res[4].get("filler"))

    def test_short_cited_sentence_is_a_claim(self):
        _, cs = claims.extract("# R\n\nA study found effects ([Fake](https://made.up/x)).")
        self.assertEqual(len(cs), 1)

    def test_rendered_as_tags(self):
        out, _, _ = run()
        html = render_report(out)
        self.assertIn('<span class="cite-warn">⚠ citation not found in any source</span>', html)
        self.assertIn('<span class="cite-note">(second-hand: mentioned by a source, not read)</span>', html)
        self.assertIn("<del>Fake</del>", html)

    def test_no_claims_still_strikes_invented_links(self):
        out, stats = enforce.apply("# R\n\nText ([x](https://made.up/x)).",
                                   {"unknown": ["https://made.up/x"], "secondhand": []}, None)
        self.assertIn("~~x~~", out)
        self.assertEqual(stats["struck"], 1)


class PromptTests(unittest.TestCase):
    def test_report_prompts_have_journalism_rules(self):
        sys.path.insert(0, str(ROOT / "engine"))
        from gpt_researcher.prompts import PromptFamily as P
        for text in (P.generate_report_prompt("q", "ctx", "web", total_words=1800),
                     P.generate_deep_research_prompt("q", "ctx", "web", total_words=2500)):
            self.assertNotIn("Author, A. A.", text)
            self.assertNotIn("own concrete and valid opinion", text)
            self.assertNotIn("[QS]", text)
            self.assertIn("No generic introductions", text)
            self.assertIn("Never invent", text)


if __name__ == "__main__":
    unittest.main()


class GapStatementTests(unittest.TestCase):
    def test_gap_statements_are_not_filler(self):
        for t in ["The sources provided do not include any direct information on microplastics.",
                  "This omission means that the report cannot provide specific findings.",
                  "The available data in the provided information does not address their effects."]:
            self.assertFalse(enforce.is_filler({"text": t, "status": "unsupported", "cited": []}), t)
        self.assertTrue(enforce.is_filler(
            {"text": "This highlights the agency's commitment to updating regulations.",
             "status": "unsupported", "cited": []}))
