import os
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from quietsource import privacy, search_options as so
from quietsource.privacy import PrivacyError, RunSettings

TODAY = date(2026, 11, 22)


class DateTests(unittest.TestCase):
    def test_parse_date_forms(self):
        self.assertEqual(so.parse_date("2024"), "2024-01-01")
        self.assertEqual(so.parse_date("2024", end=True), "2024-12-31")
        self.assertEqual(so.parse_date("2024-02", end=True), "2024-02-29")
        self.assertEqual(so.parse_date("2024-03-15"), "2024-03-15")
        with self.assertRaises(ValueError):
            so.parse_date("March 2024")

    def test_since(self):
        self.assertEqual(so.parse_since("7d", TODAY), "2026-11-15")
        self.assertEqual(so.parse_since("2w", TODAY), "2026-11-08")
        with self.assertRaises(ValueError):
            so.parse_since("soon")

    def test_build_validation(self):
        with self.assertRaises(ValueError):
            so.build(None, "2025", "2024", None)  # start after end
        with self.assertRaises(ValueError):
            so.build(None, "2024", None, "6m")  # both
        with self.assertRaises(ValueError):
            so.build(['"unbalanced'], None, None, None)
        o = so.build(["  a  ", ""], "2023", "2024-06", None)
        self.assertEqual((o.terms, o.date_from, o.date_to), (["a"], "2023-01-01", "2024-06-30"))


class EngineAdapterTests(unittest.TestCase):
    def test_openalex_translation(self):
        self.assertEqual(so.openalex_query('"tap water" microplastics -bottled'),
                         '"tap water" microplastics NOT bottled')
        self.assertEqual(so.openalex_query('site:epa.gov PFAS OR "forever chemicals"'),
                         'PFAS OR "forever chemicals"')
        self.assertEqual(so.openalex_query('a -"exact thing"'), 'a NOT "exact thing"')

    def test_openalex_filter(self):
        o = so.SearchOptions(date_from="2023-01-01", date_to="2024-06-30")
        self.assertEqual(so.openalex_filter(o),
                         "from_publication_date:2023-01-01,to_publication_date:2024-06-30")
        self.assertIsNone(so.openalex_filter(so.SearchOptions()))

    def test_ddg_range(self):
        self.assertEqual(so.ddg_timelimit(so.SearchOptions(date_from="2023-01-01",
                                                           date_to="2024-06-30"), TODAY),
                         "2023-01-01..2024-06-30")
        self.assertEqual(so.ddg_timelimit(so.SearchOptions(date_from="2026-11-20"), TODAY), "w")
        self.assertIsNone(so.ddg_timelimit(so.SearchOptions()))

    def test_searx_nearest_range(self):
        self.assertEqual(so.searx_time_range(so.SearchOptions(date_from="2026-11-20"), TODAY), "week")
        self.assertEqual(so.searx_time_range(so.SearchOptions(date_from="2026-06-01"), TODAY), "year")
        self.assertIsNone(so.searx_time_range(so.SearchOptions(date_from="2020-01-01"), TODAY))
        self.assertIsNone(so.searx_time_range(
            so.SearchOptions(date_from="2026-11-01", date_to="2026-11-05"), TODAY))

    def test_requests_shim_adds_openalex_filter(self):
        from quietsource.resilience import _RequestsWithFreshCircuit
        so.SearchOptions(date_from="2024-01-01").to_env()
        self.addCleanup(os.environ.pop, so.ENV, None)
        with mock.patch("requests.get") as get:
            _RequestsWithFreshCircuit().get("https://api.openalex.org/works",
                                            params={"search": "x"}, timeout=10)
        self.assertEqual(get.call_args.kwargs["params"]["filter"],
                         "from_publication_date:2024-01-01")

    def test_ddg_passes_date_range(self):
        from quietsource import resilience
        so.SearchOptions(date_from="2024-01-01", date_to="2024-12-31").to_env()
        self.addCleanup(os.environ.pop, so.ENV, None)
        with mock.patch("ddgs.DDGS") as DDGS:
            resilience._DDG(None).text("q", max_results=5)
        kw = DDGS.return_value.text.call_args.kwargs
        self.assertEqual(kw["timelimit"], "2024-01-01..2024-12-31")
        self.assertNotIn("backend", kw)  # DuckDuckGo's own engine blocks Tor


class ValidationTests(unittest.TestCase):
    def test_terms_need_search(self):
        s = RunSettings(search="off", docs=Path("."),
                        search_options=so.SearchOptions(terms=["x"]))
        with self.assertRaises(PrivacyError):
            privacy.validate(s)


if __name__ == "__main__":
    unittest.main()
