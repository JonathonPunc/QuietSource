"""Memory pre-check: warn before research instead of being killed mid-run."""
import io
import json
import unittest
from unittest import mock

from quietsource import resources

TAGS = {"models": [{"name": "qwen3:8b", "size": int(5.2 * resources.GB)},
                   {"name": "qwen3:4b", "size": int(2.5 * resources.GB)}]}


def fake_api(loaded=()):
    def opener_open(self, url, *a, **k):
        if url.endswith("/api/ps"):
            return io.BytesIO(json.dumps({"models": [{"name": n} for n in loaded]}).encode())
        return io.BytesIO(json.dumps(TAGS).encode())
    return mock.patch("urllib.request.OpenerDirector.open", opener_open)


class MemoryCheckTests(unittest.TestCase):
    def test_estimate_matches_measurement(self):
        with fake_api():
            need = resources.needed_gb("ollama:qwen3:8b", "http://127.0.0.1:11434")
        self.assertAlmostEqual(need, 5.2 * resources.MODEL_FACTOR + resources.APP_OVERHEAD_GB, places=1)

    def test_warns_when_short(self):
        with fake_api(), mock.patch.object(resources, "available_gb", return_value=8.0):
            w = resources.memory_warning("ollama:qwen3:8b", "http://127.0.0.1:11434")
            self.assertIn("qwen3:8b", w)
            self.assertIn("qwen3:4b", w)
            self.assertIsNone(resources.memory_warning("ollama:qwen3:4b", "http://127.0.0.1:11434"))

    def test_loaded_model_already_counted(self):
        with fake_api(loaded=["qwen3:8b"]), mock.patch.object(resources, "available_gb", return_value=2.0):
            self.assertIsNone(resources.memory_warning("ollama:qwen3:8b", "http://127.0.0.1:11434"))

    def test_unknown_means_no_warning(self):
        with mock.patch.object(resources, "available_gb", return_value=None):
            self.assertIsNone(resources.memory_warning("ollama:qwen3:8b", "http://127.0.0.1:11434"))

    def test_app_asks_before_starting(self):
        from quietsource.gui.backend import Api
        api = Api.__new__(Api)
        api._vault = mock.Mock(_key=b"k", root=__import__("quietsource.vault").vault.DEFAULT_DIR)
        api._spawn = lambda argv, run_id=None: {"ok": True, "argv": argv}
        with mock.patch.object(resources, "memory_warning", return_value="short on memory"):
            self.assertEqual(api.start_research({"question": "q"}),
                             {"ok": False, "memory_warning": "short on memory"})
            self.assertTrue(api.start_research({"question": "q", "ignore_memory": True})["ok"])


def fake_ps(models):
    def opener_open(self, url, *a, **k):
        return io.BytesIO(json.dumps({"models": models}).encode())
    return mock.patch("urllib.request.OpenerDirector.open", opener_open)


class SpeedTests(unittest.TestCase):
    URL = "http://127.0.0.1:11434"

    def test_model_in_graphics_memory_is_fast(self):
        with fake_ps([{"name": "qwen3:8b", "size": 100, "size_vram": 100}]):
            self.assertEqual(resources.ai_speed(self.URL), "gpu")

    def test_model_on_processor_is_slow(self):
        with fake_ps([{"name": "qwen3:8b", "size": 100, "size_vram": 0}]):
            self.assertEqual(resources.ai_speed(self.URL), "cpu")

    def test_partly_on_processor_counts_as_slow(self):
        # 33 of 37 layers on the card was still over an hour for Standard
        with fake_ps([{"name": "qwen3:8b", "size": 100, "size_vram": 88}]):
            self.assertEqual(resources.ai_speed(self.URL), "cpu")

    def test_unknown_when_nothing_loaded(self):
        with fake_ps([]):
            self.assertIsNone(resources.ai_speed(self.URL))

    def test_unknown_when_ollama_is_down(self):
        with mock.patch("urllib.request.OpenerDirector.open", side_effect=OSError):
            self.assertIsNone(resources.ai_speed(self.URL))

    def test_tails_is_always_processor(self):
        with fake_ps([]):
            self.assertEqual(resources.ai_speed(self.URL, tails=True), "cpu")
