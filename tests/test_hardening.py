"""Audit fixes H1 (Ollama cloud models) and H2 (crash dumps)."""
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from quietsource import privacy

ROOT = Path(__file__).resolve().parents[1]
TAGS = {"models": [
    {"name": "qwen3:8b", "model": "qwen3:8b"},
    {"name": "nomic-embed-text:latest", "model": "nomic-embed-text:latest"},
    {"name": "gpt-oss:120b-cloud", "model": "gpt-oss:120b-cloud",
     "remote_model": "gpt-oss:120b", "remote_host": "https://ollama.com:443"},
    {"name": "sneaky:latest", "remote_host": "https://ollama.com:443"},
]}


def fake_open(*a, **k):
    return io.BytesIO(json.dumps(TAGS).encode())


class CloudModelTests(unittest.TestCase):
    def test_detects_cloud_models(self):
        self.assertTrue(privacy.is_cloud_model(TAGS["models"][2]))
        self.assertTrue(privacy.is_cloud_model(TAGS["models"][3]))  # flagged by Ollama, any name
        self.assertTrue(privacy.is_cloud_model({"name": "deepseek-v3.1:671b-cloud"}))
        self.assertFalse(privacy.is_cloud_model(TAGS["models"][0]))

    def test_split_and_refuse(self):
        with mock.patch("urllib.request.OpenerDirector.open", side_effect=fake_open):
            local, cloud = privacy.ollama_models("http://127.0.0.1:11434")
        self.assertIn("qwen3:8b", local)
        self.assertIn("nomic-embed-text", local)
        self.assertIn("sneaky", cloud)
        privacy.require_local_model("ollama:qwen3:8b", local, cloud)
        for m in ("ollama:gpt-oss:120b-cloud", "ollama:sneaky", "ollama:anything:cloud"):
            with self.assertRaises(privacy.PrivacyError):
                privacy.require_local_model(m, local, cloud)

    def test_research_refuses_cloud_model(self):
        from quietsource import cli
        s = privacy.RunSettings(model="ollama:gpt-oss:120b-cloud")
        with mock.patch("urllib.request.OpenerDirector.open", side_effect=fake_open):
            with self.assertRaises(privacy.PrivacyError) as e:
                cli.check_ollama_models(s)
        self.assertIn("ollama.com", str(e.exception))

    def test_app_never_offers_cloud_models(self):
        from quietsource.gui.backend import Api
        api = Api.__new__(Api)
        api._vault = mock.Mock(_key=None, exists=lambda: True)
        with mock.patch("urllib.request.OpenerDirector.open", side_effect=fake_open):
            models = api.status()["models"]
        self.assertEqual(models, ["qwen3:8b"])

    def test_app_clarify_refuses_cloud_model(self):
        from quietsource.gui.backend import Api
        api = Api.__new__(Api)
        with mock.patch("urllib.request.OpenerDirector.open", side_effect=fake_open):
            r = api.clarify({"question": "q", "model": "gpt-oss:120b-cloud"})
        self.assertFalse(r["ok"])
        self.assertIn("cloud", r["error"])


class CrashDumpTests(unittest.TestCase):
    def run_py(self, code):
        return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                              text=True, timeout=60)

    def test_entry_point_is_not_dumpable(self):
        # python -m quietsource marks itself before importing anything else.
        src = (ROOT / "quietsource" / "__main__.py").read_text()
        self.assertLess(src.index("no_core_dumps()"), src.index("from .cli import main"))
        r = self.run_py("from quietsource.hardening import no_core_dumps, is_dumpable; "
                        "print(no_core_dumps(), is_dumpable())")
        self.assertEqual(r.stdout.split(), ["True", "False"])

    def test_child_prelude_works(self):
        from quietsource.hardening import CHILD_PRELUDE
        r = self.run_py(CHILD_PRELUDE + "import ctypes; print(ctypes.CDLL(None).prctl(3, 0, 0, 0, 0))")
        self.assertEqual(r.stdout.strip(), "0")

    def test_searxng_and_sandbox_use_it(self):
        self.assertIn("CHILD_PRELUDE", (ROOT / "quietsource" / "searxng.py").read_text())
        sb = (ROOT / "quietsource" / "sandbox.py").read_text()
        self.assertLess(sb.index("enter_namespace(keep="), sb.index("no_core_dumps()"))


class AutoLockTests(unittest.TestCase):
    def make_api(self, minutes):
        import tempfile
        from quietsource.gui import backend
        from quietsource.vault import Vault
        d = Path(tempfile.mkdtemp())
        self.prefs = mock.patch.object(backend, "PREFS", d / "ui.json")
        self.prefs.start()
        self.addCleanup(self.prefs.stop)
        api = backend.Api(d / "vault")
        api.create_vault("correct horse battery")
        api.set_prefs({"autolock_minutes": minutes})
        return api

    def test_locks_after_idle_time(self):
        api = self.make_api(5)
        t = api._last_active
        self.assertFalse(api._check_idle(t + 4 * 60))
        self.assertTrue(api.lock_state()["unlocked"])
        self.assertTrue(api._check_idle(t + 5 * 60 + 1))
        st = api.lock_state()
        self.assertFalse(st["unlocked"])
        self.assertIn("5 minutes", st["reason"])
        self.assertFalse(api.get_run("00")["ok"])  # nothing readable once locked

    def test_activity_resets_timer(self):
        api = self.make_api(5)
        api._last_active -= 4 * 60
        api.touch()
        self.assertFalse(api._check_idle(api._last_active + 4 * 60))

    def test_never_and_bad_values(self):
        api = self.make_api(0)
        self.assertFalse(api._check_idle(api._last_active + 10 ** 6))
        self.assertEqual(api.set_prefs({"autolock_minutes": 7})["autolock_minutes"], 15)
        self.assertEqual(api.set_prefs({"autolock_minutes": "30"})["autolock_minutes"], 30)

    def test_unlock_clears_reason(self):
        api = self.make_api(5)
        api._check_idle(api._last_active + 301)
        self.assertTrue(api.unlock("correct horse battery")["ok"])
        self.assertEqual(api.lock_state(), {"unlocked": True, "reason": None})


class SandboxMaskTests(unittest.TestCase):
    """Audit M1: host services' Unix sockets are hidden inside the sandbox."""

    def test_sockets_hidden_and_own_folder_kept(self):
        import os
        import tempfile
        base = os.environ.get("XDG_RUNTIME_DIR") or "/dev/shm"
        keep = tempfile.mkdtemp(prefix="ar-test-", dir=base)
        Path(keep, "marker").write_text("ok")
        code = f"""
import os, socket, sys
from pathlib import Path
from quietsource import sandbox
sandbox.enter_namespace(keep=[Path({keep!r})])
out = []
for p in ("/run/systemd/resolve/io.systemd.Resolve", "/run/dbus/system_bus_socket",
          "/run/user/%d/bus" % os.getuid(), "/run/avahi-daemon/socket"):
    s = socket.socket(socket.AF_UNIX)
    try:
        s.connect(p); out.append("REACHABLE " + p)
    except OSError:
        pass
print("|".join(out) or "none", Path({keep!r}, "marker").read_text())
"""
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                           text=True, timeout=60)
        if "user namespaces may be disabled" in r.stderr:
            self.skipTest("no user namespaces here")
        self.assertEqual(r.stdout.split(), ["none", "ok"], r.stderr[-500:])


class PdfSwitchTests(unittest.TestCase):
    def test_off_by_default_everywhere(self):
        from quietsource import cli, fallbacks
        self.assertFalse(privacy.RunSettings().read_pdfs)
        self.assertFalse(cli.settings_from_args(cli.parse_args(["research", "q"])).read_pdfs)
        self.assertTrue(cli.settings_from_args(
            cli.parse_args(["research", "q", "--read-pdfs"])).read_pdfs)
        self.assertFalse(fallbacks.READ_PDFS)

    def test_fallbacks_never_parse_pdf_when_off(self):
        from quietsource import fallbacks
        resp = mock.Mock(status_code=200, headers={"content-type": "application/pdf"},
                         content=b"%PDF-1.7 hostile")
        with mock.patch.object(fallbacks, "READ_PDFS", False), \
                mock.patch.object(fallbacks, "_pdf_text") as parse:
            self.assertIsNone(fallbacks._page_text(resp))
            parse.assert_not_called()
        # Served as HTML but really a PDF: still never parsed.
        resp.headers = {"content-type": "application/octet-stream"}
        with mock.patch.object(fallbacks, "READ_PDFS", False), \
                mock.patch.object(fallbacks, "_pdf_text") as parse:
            self.assertIsNone(fallbacks._page_text(resp))
            parse.assert_not_called()

    def test_skipped_pdf_gets_a_non_pdf_attempt(self):
        from quietsource import fallbacks
        self.assertTrue(fallbacks.is_blocked({"raw_content": None,
                                              "failure_reason": fallbacks.PDF_OFF_REASON}))

    def test_engine_scraper_rejects_pdf_when_off(self):
        import asyncio
        from gpt_researcher.scraper import scraper as eng
        s = eng.Scraper.__new__(eng.Scraper)
        import contextlib
        s.logger = mock.Mock()
        s.scraper = "bs"
        @contextlib.asynccontextmanager
        async def throttle():
            yield
        s.worker_pool = mock.Mock(throttle=throttle)
        with mock.patch.object(eng, "READ_PDFS", False), \
                mock.patch.object(eng.PyMuPDFScraper, "scrape") as parse:
            out = asyncio.run(s.extract_data_from_url("https://example.org/report.pdf", mock.Mock()))
            parse.assert_not_called()
        self.assertIsNone(out["raw_content"])
        self.assertEqual(out["failure_reason"], eng.PDF_OFF_REASON)

    def test_app_passes_switch(self):
        from quietsource.gui.backend import Api
        api = Api.__new__(Api)
        api._vault = mock.Mock(_key=b"k", root=__import__("quietsource.vault").vault.DEFAULT_DIR)
        api._spawn = lambda argv, run_id=None: {"argv": argv}
        self.assertNotIn("--read-pdfs", api.start_research({"question": "q"})["argv"])
        self.assertIn("--read-pdfs", api.start_research({"question": "q", "read_pdfs": True})["argv"])


class RemoteDnsTests(unittest.TestCase):
    """validate_url must never look names up locally when Tor resolves them."""

    def test_no_local_lookup_behind_tor(self):
        import os
        from gpt_researcher.utils import url_security as us
        with mock.patch.dict(os.environ, {"QS_REMOTE_DNS": "1"}), \
                mock.patch.object(us.socket, "getaddrinfo") as lookup:
            self.assertEqual(us.validate_url("https://www.who.int/x"), "https://www.who.int/x")
            for bad in ("http://127.0.0.1/", "http://10.0.0.5/a", "http://[::1]/",
                        "http://169.254.169.254/latest", "http://localhost:8080/",
                        "http://router.lan/", "file:///etc/passwd"):
                with self.assertRaises(us.UnsafeURLError, msg=bad):
                    us.validate_url(bad)
            lookup.assert_not_called()

    def test_flag_set_only_for_socks5h(self):
        import os
        with mock.patch.dict(os.environ, {}, clear=False):
            privacy.apply_environment(privacy.RunSettings(proxy="socks5h://127.0.0.1:9050",
                                                          searx_url="http://127.0.0.1:1"))
            self.assertEqual(os.environ.get("QS_REMOTE_DNS"), "1")
            privacy.apply_environment(privacy.RunSettings(proxy=None, searx_url="http://127.0.0.1:1"))
            self.assertIsNone(os.environ.get("QS_REMOTE_DNS"))


class SearxStartupTests(unittest.TestCase):
    """A failed Tor check at SearXNG startup is retried, then explained plainly."""

    def make(self, starts, tor_failed=True):
        from quietsource import searxng
        tries = []

        def fake_start(inst, proxy):
            tries.append(inst.port)
            inst.proc = mock.Mock(returncode=1, poll=lambda: 1)
            return starts.pop(0)
        with mock.patch.object(searxng, "installed", return_value=True), \
                mock.patch.object(searxng.Instance, "_start", fake_start), \
                mock.patch.object(searxng.Instance, "_tor_check_failed", return_value=tor_failed), \
                mock.patch.object(searxng.time, "sleep"):
            try:
                inst = searxng.Instance(proxy="socks5h://127.0.0.1:9050")
                inst.proc = mock.Mock(poll=lambda: 0)
                inst.stop()
                return "started", tries
            except searxng.SearxError as e:
                return str(e), tries

    def test_retries_then_succeeds(self):
        result, tries = self.make([False, True])
        self.assertEqual(result, "started")
        self.assertEqual(len(tries), 2)

    def test_tor_down_explained(self):
        result, tries = self.make([False, False, False])
        self.assertEqual(len(tries), 3)
        self.assertIn("systemctl restart tor", result)

    def test_other_failures_not_retried(self):
        result, tries = self.make([False], tor_failed=False)
        self.assertEqual(len(tries), 1)
        self.assertIn("exited during startup", result)
