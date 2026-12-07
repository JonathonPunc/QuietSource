import unittest
from unittest import mock

from quietsource import relevance

Q = "What are the main health effects of microplastics in drinking water?"


def R(title, url, body=""):
    return {"title": title, "body": body, "url": url}


# Shaped like the real batch: loose engines matching common words.
BATCH = [
    R("MAIN Definition & Meaning", "https://www.merriam-webster.com/dictionary/main"),
    R("Main Street Capital (MAIN)", "https://finance.yahoo.com/quote/MAIN/"),
    R("Health - Wikipedia", "https://en.wikipedia.org/wiki/Health", "Health is a state of well-being"),
    R("8 benefits of coconut water", "https://greatist.com/health/benefits-of-coconut-water",
      "Coconut water is a healthy drink"),
    R("Drinking water doesn't prevent a hangover", "http://www.bbc.com/news/health-34072712",
      "Drinking water before bed does not help, a study says"),
    R("Lidl Filialen in Lausanne", "https://www.lidl.ch/s/de-CH/filialfinder/lausanne/"),
    R("Drinking straw", "https://handwiki.org/wiki/Engineering:Drinking_straw"),
    R("Microplastics in drinking-water - World Health Organization",
      "https://www.who.int/publications/i/item/9789241516198"),
    R("Health Effects of Microplastic Exposures", "https://pmc.ncbi.nlm.nih.gov/articles/PMC10151227/",
      "microplastics found in water and food"),
    R("Microplastics", "https://en.wikipedia.org/wiki/Microplastics"),
]


class RelevanceTests(unittest.TestCase):
    def test_topic_terms_skip_question_words(self):
        self.assertEqual(relevance.topic_terms(Q), {"health", "microplastic", "drinking", "water"})

    def test_operators_removed(self):
        self.assertEqual(relevance.topic_terms('"lithium mining" site:gov.cl -battery'),
                         {"lithium", "mining"})

    def test_real_batch(self):
        kept = [r["url"] for r in relevance.filter_results(Q, BATCH)]
        self.assertEqual(kept, ["https://www.who.int/publications/i/item/9789241516198",
                                "https://pmc.ncbi.nlm.nih.gov/articles/PMC10151227/",
                                "https://en.wikipedia.org/wiki/Microplastics"])

    def test_clean_batch_mostly_kept(self):
        q = "coffee prices Brazil drought"
        batch = [R("Brazil drought pushes coffee prices up", "https://a.org/1"),
                 R("Coffee prices hit record as Brazil drought bites", "https://b.org/2"),
                 R("Arabica coffee prices and Brazil's dry season", "https://c.org/3",
                   "drought in Minas Gerais"),
                 R("Brazil coffee harvest", "https://d.org/4", "prices fall as rains return")]
        self.assertEqual(len(relevance.filter_results(q, batch)), 4)

    def test_specific_words(self):
        for w in ("microplastics", "glyphosate", "fentanyl", "xt2451"):
            self.assertTrue(relevance.is_specific(w), w)
        for w in ("water", "health", "drinking", "brazil", "coffee", "ukraine", "main"):
            self.assertFalse(relevance.is_specific(w), w)

    def test_nothing_matches_means_nothing_kept(self):
        self.assertEqual(relevance.filter_results("microplastics", BATCH[:3]), [])

    def test_generic_query_keeps_all(self):
        self.assertEqual(len(relevance.filter_results("what is the latest", BATCH)), len(BATCH))

    def test_searx_retriever_applies_filter(self):
        from gpt_researcher.retrievers.searx import searx
        raw = [{"url": r["url"], "title": r["title"], "content": r["body"]} for r in BATCH]
        resp = mock.Mock(json=lambda: {"results": raw}, raise_for_status=lambda: None)
        with mock.patch.dict("os.environ", {"SEARX_URL": "http://127.0.0.1:1"}), \
                mock.patch.object(searx, "RESULT_FILTER", relevance.filter_results), \
                mock.patch.object(searx.requests, "get", return_value=resp):
            r = searx.SearxSearch(Q)
            out = r.search(2)
        self.assertEqual([x["href"] for x in out],
                         ["https://www.who.int/publications/i/item/9789241516198",
                          "https://pmc.ncbi.nlm.nih.gov/articles/PMC10151227/"])
        self.assertEqual(r.ar_filtered, 7)
