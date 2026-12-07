# Vendored engine: GPT Researcher

- Upstream: https://github.com/assafelovic/gpt-researcher
- Pinned commit: `ddd4db36208d9c8e49f3b2436efda97baecb5433` (2026-11-09)
- License: Apache-2.0 (see `LICENSE`). Only the `gpt_researcher/` Python package is vendored; the upstream web apps, server, docs and benchmarks are not.

## Our modifications

Every change is marked with an `[QS]` comment in the code.

| File | Change | Why |
|---|---|---|
| `config/variables/default.py` | Defaults: Ollama models, Ollama embeddings, SearXNG, `CONTEXT_FILTER=keyword`, MCP disabled | Upstream defaults send data to OpenAI, Tavily and (with a key) TypeSafe |
| `scraper/pymupdf/pymupdf.py` | Removed the retry with `verify=False`; TLS failures now skip the document | Turning off certificate checks allows interception |
| `scraper/beautiful_soup/beautiful_soup.py` | Removed the 403 retry that sent a `GPT-Researcher/1.0 (+github link)` User-Agent | It told researched websites an AI research tool was visiting |
| `scraper/scraper.py` | Added optional `FALLBACK_HOOK` / `FALLBACK_FILTER`, called for failed pages after scraping | Lets the app recover pages that block Tor from alternative copies |
| `prompts.py` | Report and deep-research prompts: removed the "Author, A. A. (Year…)" example, "determine your own opinion" and the minimum length; added journalism rules (report what sources say, no filler, be specific, say when something isn't answered, never invent citations) | Small models copied the example as invented references and padded reports to reach the minimum length |
| `scraper/scraper.py` (2) | `READ_PDFS` switch: when off, `.pdf` links and PDFs served under other addresses are rejected with "PDF not read" before MuPDF sees them | A crafted PDF could exploit the parser; the app keeps PDF reading off unless the user opts in |
| `utils/url_security.py` | With `QS_REMOTE_DNS=1` (set when traffic goes through Tor via socks5h), `validate_url` checks literal IPs and local names but never resolves hostnames locally | The local lookup leaked every researched hostname to normal DNS outside Tor, and inside the sandbox it failed, so every page was rejected and only fallbacks worked |
| `retrievers/searx/searx.py` | Optional `RESULT_FILTER` hook, applied to each result's title, snippet and URL before it's counted | Lets the app drop off-topic results from loosely matching search engines |
| `retrievers/mcp/__init__.py` | Missing MCP package logged at debug, not warning | MCP is disabled by design; the warning looked like an error |
| `document/online_document.py` | `aiohttp.ClientSession(trust_env=True)` | Honor proxy settings (interim, until the Phase 1 network gate) |

Also outside the engine:
- `assets/tiktoken/`: bundled `o200k_base` encoding (SHA-256 checked) so tiktoken never downloads it from OpenAI's servers.
- `quietsource/privacy.py`: forces tracing, image generation and third-party filters off, and removes cloud API keys from the environment, before the engine is imported.

## Updating from upstream

1. Copy the new `gpt_researcher/` over a branch, re-apply the `[QS]` changes.
2. Run `python3 tools/audit_hosts.py`. Review every new host and telemetry hit before accepting with `--update`.
3. Re-read the diff of any scraper, retriever, or HTTP code.
