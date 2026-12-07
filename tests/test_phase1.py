import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from quietsource import fallbacks
from quietsource.vault import Vault, VaultError

ROOT = Path(__file__).resolve().parent.parent


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.v = Vault(self.dir / "vault")

    def test_roundtrip_and_files_are_opaque(self):
        self.v.create("correct horse battery")
        rid = self.v.save({"manifest": {"question": "secret topic"}, "report": "findings"})
        blob = (self.dir / "vault" / "runs" / f"{rid}.bin").read_bytes()
        self.assertNotIn(b"secret topic", blob)
        self.assertNotIn(b"findings", blob)
        self.assertNotIn(b"secret", (self.dir / "vault" / "vault.key").read_bytes())
        v2 = Vault(self.dir / "vault")
        v2.unlock("correct horse battery")
        self.assertEqual(v2.load(rid)["report"], "findings")
        self.assertEqual(v2.list()[0][1]["question"], "secret topic")

    def test_permissions_private(self):
        self.v.create("correct horse battery")
        rid = self.v.save({"report": "x"})
        for p in (self.dir / "vault", self.dir / "vault" / "vault.key",
                  self.dir / "vault" / "runs" / f"{rid}.bin"):
            self.assertEqual(p.stat().st_mode & 0o077, 0, p)

    def test_wrong_passphrase(self):
        self.v.create("correct horse battery")
        with self.assertRaises(VaultError):
            Vault(self.dir / "vault").unlock("wrong passphrase!")

    def test_short_passphrase_rejected(self):
        with self.assertRaises(VaultError):
            self.v.create("short")

    def test_tamper_detected(self):
        self.v.create("correct horse battery")
        rid = self.v.save({"report": "x"})
        p = self.dir / "vault" / "runs" / f"{rid}.bin"
        data = bytearray(p.read_bytes())
        data[-1] ^= 1
        p.write_bytes(bytes(data))
        with self.assertRaises(VaultError):
            self.v.load(rid)

    def test_bad_id_rejected(self):
        self.v.create("correct horse battery")
        with self.assertRaises(VaultError):
            self.v.load("../vault")

    def test_wipe(self):
        self.v.create("correct horse battery")
        self.v.save({"report": "x"})
        self.assertEqual(self.v.wipe(), 1)
        self.assertFalse((self.dir / "vault" / "vault.key").exists())
        self.assertEqual(list((self.dir / "vault" / "runs").glob("*")), [])


class FakeResp:
    def __init__(self, status=200, text="", content=b"", ctype="text/html", data=None):
        self.status_code, self.text, self.content = status, text, content or text.encode()
        self.headers = {"content-type": ctype}
        self._data = data

    def json(self):
        return self._data


ARTICLE = "<html><title>T</title><body>" + ("Real article text. " * 40) + "</body></html>"


class FallbackTests(unittest.TestCase):
    def setUp(self):
        fallbacks.reset()

    def test_is_blocked(self):
        self.assertTrue(fallbacks.is_blocked({"raw_content": None, "failure_reason": "HTTP_403"}))
        self.assertTrue(fallbacks.is_blocked({"raw_content": None,
                                              "failure_reason": "Anti-bot/challenge page detected"}))
        self.assertTrue(fallbacks.is_blocked({"raw_content": None}))
        self.assertFalse(fallbacks.is_blocked({"raw_content": None, "failure_reason": "HTTP_404"}))
        self.assertFalse(fallbacks.is_blocked({"raw_content": "ok"}))

    def test_wayback_recovery_recorded(self):
        url = "https://news.example.org/story"

        def fake_get(self_, u, timeout=0):
            if "wayback/available" in u:
                return FakeResp(ctype="application/json", data={"archived_snapshots": {
                    "closest": {"available": True, "status": "200", "timestamp": "20250301120000"}}})
            if "web.archive.org" in u:
                return FakeResp(text=ARTICLE)
            return FakeResp(status=403)

        with mock.patch("requests.Session.get", fake_get):
            out = fallbacks.recover({"url": url, "raw_content": None, "failure_reason": "HTTP_403"})
        self.assertEqual(out["url"], url)
        self.assertIn("Real article text", out["raw_content"])
        self.assertEqual(out["retrieved_via"], "Wayback Machine (2025-03-01)")
        rec = fallbacks.attempts()[0]
        self.assertEqual(rec["recovered_via"], "Wayback Machine (2025-03-01)")
        self.assertIn("web.archive.org/web/20250301120000id_/", rec["source_url"])

    def test_europe_pmc_first_for_pmc(self):
        xml = (b"<article><article-title>Paper</article-title><abstract>"
               + b"Abstract words. " * 30 + b"</abstract><body>Body.</body></article>")
        calls = []

        def fake_get(self_, u, timeout=0):
            calls.append(u)
            return FakeResp(content=xml, ctype="application/xml")

        with mock.patch("requests.Session.get", fake_get):
            out = fallbacks.recover({"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/",
                                     "raw_content": None})
        self.assertTrue(calls[0].endswith("/PMC123/fullTextXML"))
        self.assertEqual(out["retrieved_via"], "Europe PMC")

    def test_unrecovered_listed_as_gap(self):
        with mock.patch("requests.Session.get", lambda *a, **k: FakeResp(status=404)):
            self.assertIsNone(fallbacks.recover({"url": "https://x.example/a", "raw_content": None,
                                                 "failure_reason": "HTTP_403"}))
        md = fallbacks.gaps_markdown(fallbacks.attempts())
        self.assertIn("couldn't be accessed", md)
        self.assertIn("https://x.example/a (HTTP_403)", md)

    def test_fresh_circuit_uses_new_socks_username(self):
        with mock.patch.dict(os.environ, {"ALL_PROXY": "socks5h://127.0.0.1:9050"}):
            s1 = fallbacks._session(fresh_circuit=True)
            s2 = fallbacks._session(fresh_circuit=True)
        self.assertRegex(s1.proxies["https"], r"^socks5h://ar-[0-9a-f]{12}:x@127\.0\.0\.1:9050$")
        self.assertNotEqual(s1.proxies["https"], s2.proxies["https"])


class SandboxTests(unittest.TestCase):
    def test_namespace_has_no_network(self):
        code = (
            "import socket, sys\n"
            "from quietsource.sandbox import enter_namespace\n"
            "enter_namespace()\n"
            "try:\n"
            "    socket.create_connection(('1.1.1.1', 443), timeout=3)\n"
            "    print('LEAK')\n"
            "except OSError:\n"
            "    print('BLOCKED')\n"
        )
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(out.stdout.strip(), "BLOCKED", out.stderr)


if __name__ == "__main__":
    unittest.main()


class ResilienceTests(unittest.TestCase):
    def setUp(self):
        from quietsource import resilience
        self.r = resilience
        self.r.reset()
        self.sleep = mock.patch("time.sleep").start()
        self.addCleanup(mock.patch.stopall)

    def _flaky(self, fail_times, result=None):
        calls = {"n": 0}

        class Flaky:
            def __init__(self, query):
                self.query = query

            def search(self, max_results=5):
                calls["n"] += 1
                if calls["n"] <= fail_times:
                    raise ConnectionError("socks connect timeout")
                return result if result is not None else [{"href": "https://a.example"}]
        return Flaky, calls

    def test_retries_then_succeeds(self):
        cls, calls = self._flaky(2)
        out = self.r._wrap(cls)("q").search()
        self.assertEqual(out, [{"href": "https://a.example"}])
        self.assertEqual(calls["n"], 3)
        self.assertEqual(self.r.failures(), [])

    def test_gives_up_and_records(self):
        cls, calls = self._flaky(99)
        self.assertEqual(self.r._wrap(cls)("my query").search(), [])
        f = self.r.failures()[0]
        self.assertEqual((f["search"], f["query"], f["attempts"]), ("Flaky", "my query", 3))
        self.assertIn("socks connect timeout", f["error"])

    def test_each_attempt_new_circuit(self):
        with mock.patch.dict(os.environ, {"ALL_PROXY": "socks5h://127.0.0.1:9050"}):
            self.assertNotEqual(self.r.fresh_proxy(), self.r.fresh_proxy())


class SearxSettingsTests(unittest.TestCase):
    def test_private_settings(self):
        from quietsource import searxng
        cfg = json.loads(searxng.settings_yaml(8888, "socks5h://127.0.0.1:9050"))
        self.assertEqual(cfg["server"]["bind_address"], "127.0.0.1")
        self.assertFalse(cfg["server"]["limiter"])
        self.assertFalse(cfg["server"]["image_proxy"])
        self.assertEqual(len(cfg["server"]["secret_key"]), 64)
        proxies = cfg["outgoing"]["proxies"]["all://"]
        self.assertEqual(len(set(proxies)), searxng.CIRCUITS)  # one circuit each
        self.assertTrue(all(p.startswith("socks5h://sx-") and p.endswith("@127.0.0.1:9050")
                            for p in proxies))
        self.assertTrue(cfg["outgoing"]["using_tor_proxy"])
        names = {e["name"] for e in cfg["engines"]}
        self.assertEqual(names, set(cfg["use_default_settings"]["engines"]["keep_only"]))
        for blocked in ("yandex", "google", "duckduckgo", "wikipedia"):
            self.assertNotIn(blocked, names)
        self.assertTrue(all(not e["disabled"] and not e["inactive"] for e in cfg["engines"]))
        self.assertNotEqual(json.loads(searxng.settings_yaml(1, None))["server"]["secret_key"],
                            cfg["server"]["secret_key"])


class RetryBlockedTests(unittest.TestCase):
    def test_retry_adds_sources_and_notes(self):
        from quietsource import cli
        d = Path(tempfile.mkdtemp()) / "vault"
        v = Vault(d)
        v.create("long enough passphrase")
        rid = v.save({"manifest": {"question": "q", "model": "cloud:x"}, "report": "# R\n",
                      "sources": [], "claims": [],
                      "access": [{"url": "https://blocked.example/a", "reason": "HTTP_403",
                                  "recovered_via": None, "tried": []},
                                 {"url": "https://ok.example/b", "reason": "HTTP_403",
                                  "recovered_via": "Wayback Machine (2026-01-01)", "tried": []}]})
        page = FakeResp(text=ARTICLE)
        with mock.patch.dict(os.environ, {"QS_VAULT_PASSPHRASE": "long enough passphrase"}), \
                mock.patch("requests.Session.get", return_value=page) as get:
            code = cli.main(["--vault", str(d), "retry-blocked", rid, "--yes"])
        self.assertEqual(code, 0)
        self.assertEqual(get.call_count, 1)  # only the unrecovered one
        v2 = Vault(d); v2.unlock("long enough passphrase")
        rec = v2.load(rid)
        self.assertEqual(rec["sources"][0]["url"], "https://blocked.example/a")
        self.assertIn("not via Tor", rec["access"][0]["recovered_via"])
        self.assertIn("read directly (not through Tor)", rec["report"])
        self.assertTrue(any("without Tor" in w for w in rec["manifest"]["warnings"]))

    def test_retry_requires_confirmation(self):
        from quietsource import cli
        d = Path(tempfile.mkdtemp()) / "vault"
        v = Vault(d)
        v.create("long enough passphrase")
        rid = v.save({"manifest": {}, "report": "", "access": [
            {"url": "https://blocked.example/a", "reason": "x", "recovered_via": None, "tried": []}]})
        with mock.patch.dict(os.environ, {"QS_VAULT_PASSPHRASE": "long enough passphrase"}), \
                mock.patch("requests.Session.get") as get, \
                mock.patch("sys.stdin.isatty", return_value=False):
            self.assertEqual(cli.main(["--vault", str(d), "retry-blocked", rid]), 1)
        get.assert_not_called()


class LocalNeverProxiedTests(unittest.TestCase):
    def test_local_searx_bypasses_tor(self):
        from quietsource.resilience import _RequestsWithFreshCircuit
        with mock.patch.dict(os.environ, {"ALL_PROXY": "socks5h://127.0.0.1:9050"}), \
                mock.patch("requests.get") as get:
            _RequestsWithFreshCircuit().get("http://127.0.0.1:60503/search", params={"q": "x"})
            self.assertEqual(get.call_args.kwargs["proxies"], {"http": None, "https": None})
            _RequestsWithFreshCircuit().get("https://api.openalex.org/works", params={})
            self.assertTrue(get.call_args.kwargs["proxies"]["https"].startswith("socks5h://ar-"))
