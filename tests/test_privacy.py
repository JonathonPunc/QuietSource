import os
import socket
import unittest
from pathlib import Path
from unittest import mock

from quietsource import privacy
from quietsource.privacy import PrivacyError, RunSettings


def settings(**kw):
    kw.setdefault("search", "duckduckgo")
    return RunSettings(**kw)


class ValidateTests(unittest.TestCase):
    def test_cloud_model_blocked_at_maximum(self):
        with self.assertRaises(PrivacyError):
            privacy.validate(settings(model="openai:gpt-5.4", search="off", docs=Path(".")))

    def test_cloud_model_needs_convenience_and_flag(self):
        with self.assertRaises(PrivacyError):
            privacy.validate(settings(level="convenience", model="anthropic:x",
                                      search="off", docs=Path(".")))
        s = privacy.validate(settings(level="convenience", allow_cloud=True,
                                      model="anthropic:x", search="off", docs=Path(".")))
        self.assertTrue(any("Cloud" in w for w in s.warnings))

    def test_openai_provider_local_only_with_localhost_url(self):
        self.assertTrue(privacy.provider_is_local("openai:m", "http://127.0.0.1:1234/v1"))
        self.assertFalse(privacy.provider_is_local("openai:m", None))
        self.assertFalse(privacy.provider_is_local("openai:m", "https://api.openai.com/v1"))

    def test_remote_ollama_blocked(self):
        with self.assertRaises(PrivacyError):
            privacy.validate(settings(ollama_url="http://10.0.0.5:11434",
                                      search="off", docs=Path(".")))

    def test_maximum_defaults_to_tor_and_fails_closed(self):
        with mock.patch("socket.create_connection", side_effect=OSError("refused")):
            with self.assertRaises(PrivacyError) as ctx:
                privacy.validate(settings())
        self.assertIn("Refusing to run", str(ctx.exception))

    def test_maximum_with_tor_up(self):
        with mock.patch("socket.create_connection"):
            s = privacy.validate(settings())
        self.assertEqual(s.proxy, privacy.DEFAULT_TOR_PROXY)

    def test_socks5_without_remote_dns_rejected(self):
        with self.assertRaises(PrivacyError):
            privacy.check_proxy_reachable("socks5://127.0.0.1:9050")

    def test_docs_only_needs_no_network(self):
        s = privacy.validate(settings(search="off", docs=Path(".")))
        self.assertIsNone(s.proxy)

    def test_paid_search_rejected(self):
        with self.assertRaises(PrivacyError):
            privacy.validate(settings(search="tavily"))

    def test_searx_needs_url_or_local_install(self):
        with mock.patch("socket.create_connection"), \
                mock.patch("quietsource.searxng.installed", return_value=False):
            with self.assertRaises(PrivacyError):
                privacy.validate(settings(search="searx"))
        with mock.patch("socket.create_connection"), \
                mock.patch("quietsource.searxng.installed", return_value=True):
            s = privacy.validate(settings(search="searx"))
        self.assertTrue(s.searx_managed)


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.copy()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_keys_removed_and_tracking_forced_off(self):
        os.environ.update({"OPENAI_API_KEY": "x", "TAVILY_API_KEY": "y",
                           "LANGCHAIN_TRACING_V2": "true", "TYPESAFE_API_KEY": "z"})
        privacy.apply_environment(settings(proxy="socks5h://127.0.0.1:9050"))
        for k in ("OPENAI_API_KEY", "TAVILY_API_KEY", "TYPESAFE_API_KEY"):
            self.assertNotIn(k, os.environ)
        self.assertEqual(os.environ["LANGCHAIN_TRACING_V2"], "false")
        self.assertEqual(os.environ["CONTEXT_FILTER"], "keyword")

    def test_proxy_set_everywhere_but_local(self):
        privacy.apply_environment(settings(proxy="socks5h://127.0.0.1:9050"))
        for k in ("HTTPS_PROXY", "ALL_PROXY", "DDGS_PROXY", "https_proxy"):
            self.assertEqual(os.environ[k], "socks5h://127.0.0.1:9050")
        self.assertIn("127.0.0.1", os.environ["NO_PROXY"])

    def test_stale_proxy_cleared_when_none(self):
        os.environ["HTTPS_PROXY"] = "http://old:1"
        privacy.apply_environment(settings(search="off", docs=Path(".")))
        self.assertNotIn("HTTPS_PROXY", os.environ)

    def test_depth_presets_set_engine(self):
        privacy.apply_environment(settings(depth="standard"))
        self.assertEqual(os.environ["RETRIEVER"], "duckduckgo,openalex")
        self.assertEqual(os.environ["MAX_ITERATIONS"], "5")
        self.assertEqual(os.environ["CURATE_SOURCES"], "False")  # prompt too big for local models
        self.assertEqual(os.environ["SMART_TOKEN_LIMIT"], "4000")
        privacy.apply_environment(settings(depth="quick"))
        self.assertEqual(os.environ["RETRIEVER"], "duckduckgo")
        privacy.apply_environment(settings(depth="deep", search="academic"))
        self.assertEqual(os.environ["RETRIEVER"], privacy.FREE_SEARCH["academic"])

    def test_bad_depth_rejected(self):
        with self.assertRaises(PrivacyError):
            privacy.validate(settings(depth="extreme", search="off", docs=Path(".")))

    def test_tiktoken_bundle_present(self):
        privacy.apply_environment(settings(search="off", docs=Path(".")))
        cache = Path(os.environ["TIKTOKEN_CACHE_DIR"])
        self.assertTrue((cache / "fb374d419588a4632f3f557e76b4b70aebbca790").is_file())


if __name__ == "__main__":
    unittest.main()
