"""Items 2-4: source flags, corroboration and confidence, the clarify step."""
import json
import unittest
from unittest import mock

from quietsource import clarify
from quietsource.evidence import checker, enforce, export, quality

SHOP = ("Our reverse osmosis filter removes 99% of microplastics. Add to cart. Free shipping on "
        "orders over $50. Only $199.00, was $249.00, save $50.00 today.")
AFFIL = "This post contains affiliate links; we may earn a commission at no cost to you."
PR = "FOR IMMEDIATE RELEASE. Acme Corp announces a new filter. Media contact: press@acme.test"


class FlagTests(unittest.TestCase):
    def test_flags(self):
        self.assertEqual(quality.flags("https://filters.test/blog", SHOP), ["sells"])
        self.assertEqual(quality.flags("https://blog.test/x", AFFIL), ["affiliate"])
        self.assertEqual(quality.flags("https://www.prnewswire.com/x", "text"), ["press_release"])
        self.assertIn("press_release", quality.flags("https://acme.test/news", PR))
        self.assertIn("sponsored", quality.flags("https://n.test/a", "Sponsored content by Acme"))

    def test_no_flags_on_ordinary_pages(self):
        for t in ["The WHO said the risk is low. A study of 50 samples found 325 particles per litre.",
                  "Prices rose 4% in March; the checkout counter at the store was busy."]:
            self.assertEqual(quality.flags("https://who.int/x", t), [], t)
        self.assertEqual(quality.flags("/home/me/doc.pdf", SHOP), [])

    def test_weights_and_sites(self):
        self.assertGreater(quality.weight("academic"), quality.weight("commercial"))
        self.assertLess(quality.weight("news", ["sponsored"]), quality.weight("news"))
        self.assertEqual(quality.site_key("https://news.bbc.co.uk/a"), "bbc.co.uk")
        self.assertEqual(quality.site_key("https://www.epa.gov/a/b"), "epa.gov")
        self.assertEqual(quality.site_key("https://handwiki.org/wiki/Earth:X"),
                         quality.site_key("https://en.wikipedia.org/wiki/X"))
        # Different papers on the same repository are different sources.
        self.assertNotEqual(quality.site_key("https://pmc.ncbi.nlm.nih.gov/articles/PMC1/"),
                            quality.site_key("https://pmc.ncbi.nlm.nih.gov/articles/PMC2/"))
        self.assertEqual(quality.site_key("https://www.epa.gov/x"), "epa.gov")

    def test_wiki_mirrors_are_reference(self):
        self.assertEqual(quality.label("https://handwiki.org/wiki/Earth:Microplastics"), "reference")

    def test_source_types_carry_flags(self):
        out = export.source_types([{"url": "https://filters.test/a", "raw_content": SHOP}])
        self.assertEqual(out[0]["flags"], ["sells"])


FACT = "Tap water samples in the study contained an average of 5.45 particles per litre"


def src(url, text, title="t"):
    return {"url": url, "title": title, "raw_content": text}


class FakeJudge:
    """Says each listed passage that contains FACT supports the claim."""

    def __init__(self):
        self.calls = 0

    def _chat(self, system, user, schema):
        self.calls += 1
        body = user.split("Passages:\n", 1)[1]
        items = []
        import re
        for chunk in body.split("\n\n["):
            num = int(chunk.lstrip("[").split("]", 1)[0])
            m = re.search(r"[^.:]*5\.45 particles per litre[^.]*", chunk.split("\n", 1)[1])
            if m:
                items.append({"passage": num, "quote": m.group(0).strip()})
        return {"supporting": items}


class StrictFakeJudge(FakeJudge):
    """The strict check: only passages giving the figure in tap water are 'supported'."""

    def ask(self, claim, passages):
        t = passages[0].text
        return {"verdict": "supported" if "5.45" in t and "tap" in t else "partial"}


class CorroborationTests(unittest.TestCase):
    def run_it(self, sources, primary_url, status="supported", ptype="academic", pflags=()):
        claim = {"cid": 0, "text": FACT + ".", "status": status, "quote": FACT,
                 "source_url": primary_url, "source_type": ptype, "source_flags": list(pflags)}
        summary = checker.corroborate([claim], sources, StrictFakeJudge(), progress=lambda *_: None)
        return claim, summary

    def test_independent_sources_counted(self):
        sources = [src("https://pmc.ncbi.nlm.nih.gov/1", FACT + " in 2019."),
                   src("https://www.who.int/report",
                       "One survey of household taps reported 5.45 particles per litre on average."),
                   src("https://www.bbc.co.uk/news/1",
                       "Scientists measured a mean of 5.45 particles per litre in drinking water from kitchen taps."),
                   src("https://other.test/x", "Something unrelated about rivers and fish.")]
        c, s = self.run_it(sources, "https://pmc.ncbi.nlm.nih.gov/1")
        self.assertEqual(c["independent_sources"], 3)
        self.assertEqual(c["confidence"], "high")
        self.assertEqual(s["corroborated"], 1)

    def test_same_site_and_copies_not_counted(self):
        sources = [src("https://en.wikipedia.org/wiki/A", FACT + " (Smith 2019)."),
                   src("https://handwiki.org/wiki/A", FACT + " (Smith 2019)."),
                   src("https://de.wikipedia.org/wiki/A", "Auch: " + FACT + " sagen Forscher.")]
        c, s = self.run_it(sources, "https://en.wikipedia.org/wiki/A", ptype="reference")
        # de.wikipedia is the same organisation; handwiki is the same wording.
        self.assertEqual(c["independent_sources"], 1)
        self.assertEqual(c["confidence"], "low")
        self.assertEqual(s["single_source"], 1)
        self.assertTrue(all(not x["independent"] for x in c["corroboration"]))

    def test_partial_match_not_counted(self):
        sources = [src("https://pmc.ncbi.nlm.nih.gov/articles/PMC1/", FACT + " in 2019."),
                   src("https://pmc.ncbi.nlm.nih.gov/articles/PMC2/",
                       "Bottled water held 5.45 particles per litre in one brand tested.")]
        c, _ = self.run_it(sources, "https://pmc.ncbi.nlm.nih.gov/articles/PMC1/")
        self.assertEqual(c["independent_sources"], 1)
        self.assertEqual(c["corroboration"][0]["note"], "only partly states it")

    def test_confidence_levels(self):
        f = checker.confidence
        one = {"status": "supported", "source_type": "academic", "corroboration": []}
        self.assertEqual(f(one), "medium")
        self.assertEqual(f({**one, "source_type": "web"}), "low")
        self.assertEqual(f({**one, "source_flags": ["sells"]}), "low")
        two = {**one, "corroboration": [{"independent": True, "type": "web", "flags": []}]}
        self.assertEqual(f(two), "high")
        self.assertEqual(f({**two, "status": "partial"}), "medium")
        self.assertEqual(f({"status": "contradicted"}), "disputed")
        self.assertIsNone(f({"status": "unsupported"}))


class CommercialMarkTests(unittest.TestCase):
    def test_note_when_only_commercial_evidence(self):
        from quietsource.evidence import claims as claims_mod
        report = "# R\n\nA filter removes 99% of microplastics from tap water at home ([F](https://filters.test/a)).\n"
        marked, found = claims_mod.extract(report)
        c = {"cid": found[0].cid, "text": found[0].text, "status": "supported",
             "cited": ["https://filters.test/a"], "from_cited_source": True,
             "source_flags": ["sells"], "corroboration": []}
        out, stats = enforce.apply(marked, {"unknown": [], "secondhand": []}, [c])
        self.assertIn("commercial interest", out)
        self.assertEqual(stats["commercial"], 1)
        c["corroboration"] = [{"independent": True, "flags": []}]
        out, stats = enforce.apply(marked, {"unknown": [], "secondhand": []}, [c])
        self.assertEqual(stats["commercial"], 0)


class ExportTests(unittest.TestCase):
    def test_factcheck_columns(self):
        c = {"cid": 0, "text": "x", "status": "supported", "quote": "q", "source_url": "u",
             "source_type": "academic", "source_flags": ["sells"], "independent_sources": 2,
             "confidence": "high", "corroboration": [{"url": "https://b.test", "independent": True}]}
        row = export.factcheck_rows([c])[0]
        self.assertEqual(row["Confidence"], "high")
        self.assertEqual(row["Also stated by"], "https://b.test")
        self.assertIn("Sells", row["Source flags"])
        self.assertIn("**Confidence:** high (2 independent sources)", export.factcheck_markdown([c], "q"))


class ClarifyTests(unittest.TestCase):
    def test_suggest_cleans_model_output(self):
        j = mock.Mock()
        j._chat.return_value = {
            "refined_question": "  What battery fault affects the Motorola XT2451-2?  ",
            "entities": [{"term": "XT2451-2", "meaning": "a Motorola phone model", "sure": False},
                         {"term": "", "meaning": "x", "sure": True}, "junk"],
            "ambiguities": [{"issue": "Which country?", "options": ["US", "EU", ""]},
                            {"issue": "No options", "options": []}],
            "search_terms": ['"XT2451-2" battery', "", "a", "b", "c", "d"]}
        s = clarify.suggest("battery xt2451-2?", j)
        self.assertEqual(s["refined_question"], "What battery fault affects the Motorola XT2451-2?")
        self.assertEqual([e["term"] for e in s["entities"]], ["XT2451-2"])
        self.assertEqual(s["ambiguities"], [{"issue": "Which country?", "options": ["US", "EU"]}])
        self.assertEqual(len(s["search_terms"]), 4)
        self.assertIn("not a search", clarify.as_text(s))

    def test_cli_args(self):
        from quietsource import cli
        a = cli.parse_args(["research", "q", "--corroborate", "--note", "X is Y", "--note", " "])
        s = cli.settings_from_args(a)
        self.assertTrue(s.corroborate)
        self.assertEqual(s.notes, ["X is Y"])
        a = cli.parse_args(["research", "q", "--corroborate", "--no-check"])
        self.assertFalse(cli.settings_from_args(a).corroborate)  # needs the claim check

    def test_gui_passes_options(self):
        from quietsource.gui.backend import Api
        api = Api.__new__(Api)
        api._vault = mock.Mock(_key=b"k", root=__import__("quietsource.vault").vault.DEFAULT_DIR)
        api._spawn = lambda argv, run_id=None: {"argv": argv}
        argv = api.start_research({"question": "q", "corroborate": True,
                                   "notes": ["X is Y", ""], "terms": ['"X" battery']})["argv"]
        self.assertIn("--corroborate", argv)
        self.assertEqual(argv[argv.index("--note") + 1], "X is Y")
        self.assertEqual(argv.count("--note"), 1)
        argv = api.start_research({"question": "q", "corroborate": True, "check": False})["argv"]
        self.assertNotIn("--corroborate", argv)
