import unittest
from unittest import mock

from quietsource.evidence import checker, claims, export, leads, passages, quality
from quietsource.gui.render import render_report

REPORT = """> **⚠ Check these citations.** 1 of 3.
>
> - https://x.org

# Title

Microplastics were found in tap water (e.g. in 2019 samples) at up to 10,000 particles per litre ([WHO, 2022](https://who.int/a)). Dr. Smith said levels are rising in most cities. The EEA notes 3.5 times higher counts in bottled water ([EEA](https://eea.europa.eu/b)).

- Laboratory studies show oxidative stress in animal models at high doses.

| Study type | Min /L | Max /L |
|---|---|---|
| Drinking water | 0 | 10,000 |

## References

WHO. (2022). Microplastics in drinking-water. https://who.int/a
"""


class ClaimExtractionTests(unittest.TestCase):
    def test_claims_and_skips(self):
        marked, cs = claims.extract(REPORT)
        texts = [c.text for c in cs]
        self.assertEqual(len(cs), 5)
        self.assertTrue(texts[0].startswith("Microplastics were found"))  # e.g. didn't split
        self.assertTrue(texts[1].startswith("Dr. Smith"))
        self.assertIn("3.5 times", texts[2])
        self.assertEqual(texts[4], "Study type: Drinking water; Min /L: 0; Max /L: 10,000")
        self.assertEqual(cs[0].cited, ["https://who.int/a"])
        self.assertFalse(any("x.org" in t for t in texts))  # warning block skipped
        self.assertFalse(any("WHO. (2022)" in t for t in texts))  # references skipped
        self.assertEqual(claims.strip_markers(marked), REPORT.rstrip("\n"))

    def test_foreign_markers_removed(self):
        evil = "# T\n\nA sentence with enough words in it9 to count here."
        marked, cs = claims.extract(evil)
        self.assertEqual(marked.count(claims.OPEN), 1)
        self.assertNotIn("9", marked)


class RenderTests(unittest.TestCase):
    def test_claim_spans_with_status(self):
        marked, cs = claims.extract(REPORT)
        html = render_report(marked, {0: "supported", 2: "contradicted"})
        self.assertIn('class="claim st-supported" data-claim="0"', html)
        self.assertIn('class="claim st-contradicted" data-claim="2"', html)
        self.assertIn('class="claim st-none" data-claim="1"', html)
        self.assertEqual(html.count('data-claim="4"'), 3)  # table row: every cell
        self.assertNotIn("", html)

    def test_unbalanced_markers_dropped(self):
        html = render_report("Text 1 with a stray marker and no close.")
        self.assertNotIn("<span class=\"claim", html)
        self.assertNotIn("", html)
        self.assertNotIn("1", html)


class PassageTests(unittest.TestCase):
    def test_search_prefers_matching_numbers(self):
        src = [{"url": "a", "title": "A", "raw_content": "Counts ranged from 0 to 10,000 particles per litre in tap water samples."},
               {"url": "b", "title": "B", "raw_content": "Tap water samples were collected in many cities across Europe and Asia."}]
        idx = passages.Index(passages.split_sources(src))
        self.assertEqual(idx.search("tap water up to 10,000 particles", k=1)[0].url, "a")

    def test_split_long_source(self):
        src = [{"url": "a", "title": "A", "raw_content": "word " * 1000}]
        ps = passages.split_sources(src)
        self.assertGreater(len(ps), 8)
        self.assertTrue(all(len(p.text.split()) <= passages.PASSAGE_WORDS for p in ps))


class QuoteCheckTests(unittest.TestCase):
    P = "Microplastics have been detected in drinking water, with particle counts ranging from 0 to 10,000 particles per litre."

    def test_exact_and_normalised(self):
        self.assertTrue(checker.quote_in("particle counts ranging from 0 to 10,000", self.P))
        self.assertTrue(checker.quote_in("Particle  counts ranging from 0 to 10,000 particles", self.P))

    def test_invented_quote_rejected(self):
        self.assertFalse(checker.quote_in("particle counts ranging from 0 to 50,000", self.P))
        self.assertFalse(checker.quote_in("microplastics cause cancer in adults", self.P))
        self.assertFalse(checker.quote_in("drinking water", self.P))  # too short to count


class CheckerFlowTests(unittest.TestCase):
    """Verdict handling with a fake model (no Ollama needed)."""

    SOURCES = [{"url": "https://who.int/a", "title": "WHO", "raw_content":
                "Microplastics have been detected in drinking water, with particle counts "
                "ranging from 0 to 10,000 particles per litre in individual samples."}]

    def run_with(self, verdict, confirm=True, contra=None):
        judge = mock.Mock()
        judge.ask.return_value = verdict
        judge.confirm_contradiction.return_value = confirm
        judge.find_contradiction.return_value = contra or {"contradicted": False, "passage": 0, "quote": ""}
        _, cs = claims.extract("# T\n\nCounts in drinking water reach 10,000 particles per litre ([WHO](https://who.int/a)).")
        return checker.check_claims(cs, self.SOURCES, judge, progress=lambda *_: None)[0]

    def test_supported_needs_real_quote(self):
        r = self.run_with({"verdict": "supported", "passage": 1, "quote": "ranging from 0 to 10,000 particles per litre", "explanation": ""})
        self.assertEqual((r["status"], r["from_cited_source"], r["quote_verified"]), ("supported", True, True))
        r = self.run_with({"verdict": "supported", "passage": 1, "quote": "ranging up to 99,000 particles", "explanation": ""})
        self.assertEqual(r["status"], "unsupported")

    def test_contradiction_must_be_confirmed(self):
        v = {"verdict": "contradicted", "passage": 1, "quote": "ranging from 0 to 10,000 particles per litre", "explanation": ""}
        self.assertEqual(self.run_with(v, confirm=True)["status"], "contradicted")
        self.assertEqual(self.run_with(v, confirm=False)["status"], "unsupported")

    def test_contradiction_found_after_not_supported(self):
        r = self.run_with({"verdict": "not_supported", "passage": 0, "quote": "", "explanation": ""},
                          contra={"contradicted": True, "passage": 1, "quote": "ranging from 0 to 10,000 particles per litre"})
        self.assertEqual(r["status"], "contradicted")


class LeadRankingTests(unittest.TestCase):
    def test_specific_beats_vague(self):
        specific = leads.specificity("The Springfield plant switched to Acme Filters in March 2024 for $2.1 million")
        vague = leads.specificity("they changed stuff at some point and it was expensive")
        self.assertGreater(specific, vague)

    def test_relevance(self):
        q = "contracts for the Springfield water treatment plant"
        self.assertGreater(leads.relevance("Springfield treatment plant contracts went to Acme", q, []),
                           leads.relevance("I like hiking in the mountains", q, []))

    def test_show_all_vs_top(self):
        ls = [{"claim": f"c{i}", "quote": "q", "url": "u", "site": "s", "posted": "",
               "status": "unverified"} for i in range(15)]
        self.assertIn("Showing the top 10 of 15", export.leads_markdown(ls, "q", show_all=False))
        self.assertIn("## 15.", export.leads_markdown(ls, "q", show_all=True))


class QualityTests(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(quality.label("https://www.who.int/x"), "official")
        self.assertEqual(quality.label("https://www.epa.gov/x"), "official")
        self.assertEqual(quality.label("https://pmc.ncbi.nlm.nih.gov/articles/PMC1/"), "academic")
        self.assertEqual(quality.label("https://www.bbc.co.uk/news/x"), "news")
        self.assertEqual(quality.label("https://en.wikipedia.org/wiki/X"), "reference")
        self.assertEqual(quality.label("https://www.reddit.com/r/x"), "forum")
        self.assertEqual(quality.label("https://acme-filters.com/blog"), "commercial")


class ExportTests(unittest.TestCase):
    def test_references_dont_invent(self):
        src = [{"url": "https://www.who.int/a", "title": "Microplastics in drinking-water"}]
        apa = export.references(src, "apa", "2026-11-23T02:59:00+00:00")
        self.assertIn("(n.d.)", apa)
        self.assertIn("Retrieved November 23, 2026, from https://www.who.int/a", apa)
        for style in export.STYLES:
            self.assertIn("who.int", export.references(src, style, None))

    def test_factcheck_sheet(self):
        c = [{"cid": 0, "text": "Claim A", "status": "contradicted", "quote": "Q", "source_url": "u",
              "source_title": "T", "source_type": "official", "cited": ["x"], "from_cited_source": False,
              "explanation": "e"}]
        md = export.factcheck_markdown(c, "question")
        self.assertIn("CONTRADICTED", md)
        self.assertIn("different source from the one the report cites", md)
        csv = export.factcheck_csv(c)
        self.assertIn("Editor check", csv.splitlines()[0])


if __name__ == "__main__":
    unittest.main()


class Phase2FixTests(unittest.TestCase):
    def test_reference_entries_are_not_evidence(self):
        self.assertTrue(checker.looks_like_reference(
            "Qian N, Gao X, Lang X, et al. ( 2024 ). Rapid single-particle chemical imaging"))
        self.assertFalse(checker.looks_like_reference(
            "A 2023 study by Smith et al. found that 50% of samples contained fibres"))

    def test_reference_quote_downgraded(self):
        judge = mock.Mock()
        src = [{"url": "https://a.org", "title": "A", "raw_content":
                "Qian N, Gao X, Lang X, et al. (2024). Rapid single-particle chemical imaging of "
                "nanoplastics by SRS microscopy. Proc Natl Acad Sci. Other text follows here."}]
        judge.ask.return_value = {"verdict": "supported", "passage": 1, "explanation": "",
                                  "quote": "Qian N, Gao X, Lang X, et al. (2024). Rapid single-particle chemical imaging"}
        _, cs = claims.extract("# T\n\nA 2024 study by Qian found nanoplastics in bottled water samples.")
        r = checker.check_claims(cs, src, judge, progress=lambda *_: None)[0]
        self.assertEqual(r["status"], "unsupported")
        self.assertIn("reference-list", r["explanation"])

    def test_retry_varies_then_repairs(self):
        j = checker.Judge("ollama:m", "http://127.0.0.1:1", 1000)
        ok = mock.Mock(status_code=200)
        ok.raise_for_status = lambda: None
        ok.json.return_value = {"message": {"content": "{'verdict': 'supported', passage: 1, "
                                                       "\"quote\": \"x y z\", \"explanation\": \"\"}"}}
        bad = mock.Mock()
        bad.raise_for_status.side_effect = checker.requests.HTTPError("500")
        with mock.patch.object(j.http, "post", side_effect=[bad, bad, ok]) as post, \
                mock.patch("time.sleep"):
            out = j.ask("claim", [])
        self.assertEqual(out["verdict"], "supported")
        temps = [c.kwargs["json"]["options"]["temperature"] for c in post.call_args_list]
        self.assertEqual(temps, [0.0, 0.3, 0.2])
        self.assertEqual(post.call_args_list[2].kwargs["json"]["format"], "json")

    def test_forum_queries_short(self):
        qs = leads.search_query("What are the main health effects of microplastics in drinking "
                                "water, according to current research?", [])
        self.assertTrue(all(len(q.split()) <= 3 for q in qs))
        self.assertNotIn("according", " ".join(qs))
