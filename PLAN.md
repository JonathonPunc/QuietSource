# Quiet Source — Project Plan

*Working name. Drafted 2026-11-21.*

**Status (2026-11-23):** Phases 0–2 done, plus an early desktop app (pulled forward from Phase 3). Since then: blocked-PDF recovery, a private SearXNG inside the sandbox, the ask-before-VPN retry, and the Tails build (offline bundle + installer, tested here; not yet tested on a real Tails stick). Lessons so far: local models need explicit context budgeting (Ollama silently truncates long prompts, which led to invented citations), and DuckDuckGo's own engine blocks Tor, so web search over Tor relies on the other engines `ddgs` uses.

## 1. What we're building

A desktop research agent that takes a question, searches the web and the user's own documents, and writes a report in which **every claim links to the exact evidence behind it**. Built first for **journalists**, also useful for **students and researchers**.

Three things set it apart from ChatGPT/Gemini/Perplexity deep research and from GPT Researcher as-is:

1. **Claim-level evidence**: each sentence links to the exact quote, URL, retrieval date and an archived copy of the page, not just "sources at the bottom".
2. **Shows its work**: a full research trail of what it searched, read, skipped and why, plus where sources contradict each other.
3. **Private by default**: local AI models, optional free search, Tor routing, encrypted storage. Nothing leaves the machine unless the user chooses it.

## 2. Principles

- **Private by default.** Every default is the most private option. Anything that contacts the outside world is opt-in, visible in the UI, and logged in the research trail.
- **No silent network calls.** The app knows and lists every host it can contact. A connection that isn't on the list is a bug.
- **Show, don't assert.** No claim without evidence. If the agent can't support a claim, it says so.
- **Disagreement is information.** Conflicting sources are shown, not quietly resolved.
- **The journalist decides.** The app finds and organizes; it never publishes, contacts anyone, or acts outside the research task.
- **Legal methods only.** Public web, public records, academic databases, and the user's own files. No bypassing paywalls, logins or access controls.

## 3. Threat model

**Who we protect:** the journalist, their sources, and their unpublished story.

**Who might be watching:**

| Adversary | What they could learn | Mitigation |
|---|---|---|
| AI provider (OpenAI, etc.) | Questions, documents, findings | Local models by default; cloud models opt-in with a warning |
| Search provider | Every query | SearXNG / DuckDuckGo over Tor, or search off |
| **Websites being researched** | The journalist's IP, i.e. that someone is investigating them | All traffic through Tor (or a VPN at minimum), with a kill switch |
| ISP / local network | Which sites are visited | Tor / VPN |
| Someone who seizes the laptop | Research, documents, history | Encrypted storage, no plaintext logs, one-click wipe; Tails leaves nothing behind |
| Malicious web pages | Prompt injection into the agent, tracking pixels, exploits | Pages are treated as data only; no JavaScript by default; sandboxed fetching |

**Out of scope (documented, not solved):** a compromised operating system or hardware, a targeted state-level attacker, and the journalist's own operational security outside the app.

## 4. Architecture

```
┌──────────────────────────── Desktop window (native, no open port) ──────────────────────────┐
│  Ask question · pick privacy level · pick model · pick sources · review report & evidence     │
└───────────────────────────────────────────────┬───────────────────────────────────────────────┘
                                                │ in-process Python API (no localhost web server)
┌───────────────────────────────────────────────▼───────────────────────────────────────────────┐
│ Research engine (forked GPT Researcher): planner → researchers → writer                       │
│ Evidence layer (NEW): claim extraction · quote matching · contradiction check · research trail│
├──────────────┬───────────────────┬────────────────────────┬───────────────────────────────────┤
│ Model layer  │ Search layer      │ Document layer         │ Storage layer                     │
│ Ollama /     │ SearXNG, DDG,     │ PDF, Word, Excel, CSV, │ Encrypted project vault           │
│ llama.cpp /  │ OpenAlex, arXiv,  │ PPT, Markdown, text    │ reports · evidence · page archive │
│ vLLM / cloud │ Semantic Scholar, │ (local only)           │ no plaintext logs                 │
│ (opt-in)     │ PubMed, or OFF    │                        │                                   │
└──────────────┴─────────┬─────────┴────────────────────────┴───────────────────────────────────┘
                         │ ALL outbound traffic
                ┌────────▼────────┐
                │ Network gate    │  allowlist · Tor / VPN / direct · kill switch · request log
                └─────────────────┘
```

### 4.1 Research engine
- **Fork GPT Researcher** (Apache-2.0, active, ~30k stars). Use its Python engine only. **Don't use its Next.js web app**, which loads Plausible and Google Analytics.
- Keep: planner/researcher/writer flow, Deep Research mode, local-document research, retriever system, model switching.
- Keep the fork close to upstream so security fixes can be merged in. Put our changes in clearly separated modules where possible.

### 4.2 Evidence layer (the core new work)
- **Evidence store:** every fetched page/document is saved (archived copy plus hash) with URL, title, author/publisher if known, and retrieval time.
- **Claim extraction:** after writing, split the report into individual claims.
- **Quote matching:** for each claim, find the supporting passage(s) in the evidence store. A claim with no match is flagged "unsupported" and shown in red, never silently kept.
- **Contradiction check:** look for evidence that disagrees with each claim, and show both sides.
- **Source quality labels:** primary document / official record / academic / news / secondary / user-generated. A label, not a verdict.
- **Research trail:** a timeline of every query, page fetched, page skipped (and why), and model step.
- **Exports:** Markdown, PDF, Word; citation styles AP, APA, MLA, Chicago; an **editor's fact-check sheet** (claim → evidence → source → status).
- **Leads (deep mode):** a separate pass over public forums and discussion sites (Reddit, Hacker News, Stack Exchange, Lemmy, Mastodon, niche forums via targeted search; free public APIs where they exist). Extract specific, checkable claims with quote, post link and date. Check each against authoritative sources and label it corroborated / contradicted / unverified. Shown in its own "Leads to check (unverified)" section, never mixed into the main findings; a corroborated lead enters the report citing the corroborating source. Rules: public posts only, no logins, no collecting usernames or post histories. Expect patchy Reddit coverage over Tor. Default view ranks leads by relevance and specificity (names, dates, numbers, places), never by popularity; **"show all leads"** (`--all-leads`, GUI toggle) lists every claim found, however obscure, ranked but never removed.
- **Verify by machine, not by trust:** quote matching is a string/semantic match against stored text, so a reader can confirm the quote really exists in the archived copy.

### 4.3 Model layer
- User picks a model in the UI. Uses GPT Researcher's `FAST_LLM` / `SMART_LLM` / `STRATEGIC_LLM` (`provider:model`) and `EMBEDDING`.
- **Local first:** Ollama (list installed models automatically), llama.cpp server, LM Studio / any OpenAI-compatible local server, vLLM.
- **Cloud opt-in:** OpenAI, Anthropic, Google, Mistral, OpenRouter, etc., behind a clear "your questions and documents will be sent to X" warning.
- **Defaults:** change every OpenAI default to local. Ship a tested "recommended models" list per hardware tier (laptop CPU / 8 GB GPU / 16 GB+ GPU / Apple Silicon), but let users choose anything.
- Test which open models handle the agent's structured output reliably; the GPT Researcher docs warn that small models can fail.

### 4.4 Search layer (optional)
| Option | Key needed | Privacy | Default |
|---|---|---|---|
| Off: documents only (`REPORT_SOURCE=doc`) | No | Best | Available |
| SearXNG, self-hosted or chosen instance (`SEARX_URL`) | No | Very good | **Default web search** |
| DuckDuckGo (`ddgs`) | No | Good | Fallback |
| OpenAlex, arXiv, Semantic Scholar, PubMed Central | No (optional keys) | Good | On for "study" mode |
| Paid APIs (Tavily, Brave, Google, etc.) | Yes | Weakest | Opt-in only |

### 4.5 Network gate
- One place that **all** outbound HTTP goes through: the engine, scrapers, retrievers, model clients.
- Modes: **Tor** (SOCKS5 with remote DNS, `socks5h`), **VPN/system**, **direct**. **Kill switch:** if the selected route is down, nothing goes out.
- **Allowlist:** only hosts needed for the current settings. Everything else is blocked and logged.
- Per-request log shown in the research trail.
- On Linux, enforce at the OS level as well (run the engine in a network namespace or firewall it so it can only reach Tor), so a library that ignores proxy settings still can't leak. On Tails, the OS already enforces this.

### 4.5a Sites that block Tor
Many publishers block or challenge Tor exits (seen in the first test run: ScienceDirect, MDPI, ACS, PMC anti-bot pages). We never solve CAPTCHAs or evade bot detection. Instead, in order:
1. **Alternative copy:** official APIs (OpenAlex, Crossref, Unpaywall open-access copies, Europe PMC full text, arXiv, Semantic Scholar), then the Wayback Machine. Archive copies mean the target site never sees a visit; show the archive date.
2. **Fresh Tor circuit:** one retry on a new circuit.
3. **Ask before a less private route:** "N sites blocked Tor. Retry through your VPN? They'll see your VPN's IP." Never automatic at Maximum; can be a saved setting at Balanced.
4. **Record the gap:** blocked sources appear in the research trail and the report ("Couldn't access X; used the abstract from OpenAlex").
5. **Manual add:** the journalist can download with their own legitimate access and drop the file into the documents folder.
- Support Tor bridges (obfs4, Snowflake) for users on networks that censor Tor itself.

### 4.6 Storage layer
- One **encrypted vault per project** (e.g. gocryptfs or an encrypted SQLite/SQLCipher database), unlocked with a passphrase.
- Replace GPT Researcher's plaintext `logs/research_*.json` and `outputs/` with vault storage.
- No telemetry, no crash reporting, no update pings. Updates are manual, or opt-in and over Tor.
- **Wipe:** delete a project's key, and therefore its data, in one action.
- Warn if swap or the app folder isn't encrypted.

### 4.7 Interface
- **Native desktop window with no open network port.** Recommended: **pywebview** (system WebKit/GTK on Linux) calling Python directly through its JS API, so there's no localhost web server for other software or websites to reach. Fallback: Qt (PySide6). Must be tested on Tails.
- Privacy level, model and active network route shown at all times.
- Report view: click any sentence to see its evidence, archived page, and conflicting sources.

## 5. Privacy levels

| | **Maximum** | **Balanced** | **Convenience** |
|---|---|---|---|
| Model | Local only | Local only | Cloud allowed (warned) |
| Search | SearXNG / DDG over Tor, or off | SearXNG / DDG over VPN | Any, including paid APIs |
| Network | Tor + kill switch | VPN + kill switch | Direct allowed |
| Page fetching | Text only, no JavaScript | Text only by default | JavaScript rendering allowed |
| Storage | Encrypted vault; amnesic on Tails | Encrypted vault | Encrypted vault |

Default is **Maximum**. Lowering the level requires a deliberate choice and shows what changes.

## 6. Platforms: one codebase, two builds

| | **Linux build** | **Tails build** |
|---|---|---|
| Package | AppImage first; .deb / Flatpak later | Self-contained bundle installed into Tails Persistent Storage |
| Network | Tor/VPN/direct, enforced by the network gate plus OS sandbox | Always Tor, enforced by Tails |
| Models | Any size, GPU supported | Small CPU-friendly models by default; Ollama and models kept in Persistent Storage |
| Storage | Encrypted vault in the home folder | Vault inside Persistent Storage only |
| Docker | Optional | Not used |

- The app **detects Tails** and switches to the Tails profile automatically.
- **Tails requirements to document:** 64 GB+ USB, 16 GB+ RAM recommended, slower runs (estimate 10–30 min; to be measured).
- **Later:** macOS and Windows builds from the same code; Whonix and Qubes as documented advanced setups.

## 7. Required changes to GPT Researcher (from the code audit)

Audited upstream commit `ddd4db3` (2026-11-09):

1. **Don't ship the Next.js frontend.** It loads Plausible and Google Analytics (`frontend/nextjs/app/layout.tsx`).
2. **Route all HTTP through the network gate.** There's no proxy support. `requests` honors proxy environment variables, but `aiohttp` in `document/online_document.py` doesn't (no `trust_env`).
3. **Bundle the tiktoken encoding file** so it doesn't download from OpenAI's servers on first use.
4. **Replace plaintext logs and outputs** (`backend/server/logging_config.py`, `backend/utils.py`) with vault storage.
5. **Remove the `verify=False` retry** in `scraper/pymupdf/pymupdf.py`, which turns off HTTPS checks.
6. **Change defaults** in `config/variables/default.py` from OpenAI to local models, and from Tavily to SearXNG.
7. **Remove `https://app.gptr.dev` from allowed origins** in `backend/server/app.py`, or drop the HTTP server entirely (preferred, see 4.7).
8. Keep LangSmith tracing, the Jev/TypeSafe filter, image generation, Firecrawl and all paid retrievers **disabled and hidden** except in Convenience mode.
9. **Re-audit on every upstream merge**, using a script that lists every host in the code and fails CI on new ones.

## 8. Build phases

**Phase 0: Foundations (week 1–2)**
- Set up repo, fork GPT Researcher, pin the version.
- Apply audit fixes 3–7; private defaults.
- Get one research run working end to end with Ollama plus SearXNG, from the command line.
- Write the "host list" audit script.

**Phase 1: Network gate & storage (week 3–4)**
- Network gate with Tor/VPN/direct modes, kill switch and request log.
- Linux OS-level enforcement (network namespace / firewall).
- Encrypted project vault; remove plaintext logs.
- Tor-block handling (4.5a): alternative copies, circuit retry, ask-before-VPN, gaps recorded.
- Test: a run in Maximum mode makes zero non-Tor connections, verified by packet capture.

**Phase 2: Evidence layer (week 5–8)**
- Evidence store with page archives and hashes.
- Claim extraction, quote matching, unsupported-claim flags.
- Research trail.
- Contradiction check and source quality labels.
- Leads pass for deep mode (forums → checkable claims → corroboration status).

**Phase 3: Desktop app (week 9–11)**
- pywebview UI: question, settings, privacy level, live progress, report with clickable evidence.
- Exports: Markdown/PDF/Word, citation styles, fact-check sheet.
- Model picker (auto-lists Ollama models) and source picker.

**Phase 4: Tails build (week 12–14)**
- Tails detection and profile.
- Persistent Storage installer; Ollama and models on the USB.
- Benchmark small models on CPU; pick recommended defaults.
- Usability test on a real Tails USB.

**Phase 5: Hardening & release (week 15+)**
- Prompt-injection tests (malicious pages trying to steer the agent).
- External security review if possible.
- Docs: install guides, threat model, "what this does and doesn't protect".
- Feedback from journalists and press-freedom organizations; first public release.

*Timeline assumes one developer part-time-plus; treat as rough.*

## 9. Tech choices

| Area | Choice | Why |
|---|---|---|
| Language | Python 3.12+ | GPT Researcher is Python |
| Research engine | Forked GPT Researcher | Active, model- and search-agnostic, local docs |
| Local models | Ollama (primary), llama.cpp / vLLM / OpenAI-compatible | Most popular, easy model management |
| Search | SearXNG (default), DuckDuckGo, academic APIs | Free, no account |
| Tor | System Tor (Linux), Tails' Tor (Tails) | Don't bundle our own Tor client |
| UI | pywebview (fallback PySide6) | Native window, no open port, light |
| Storage | SQLCipher or gocryptfs vault | Encrypted at rest |
| Packaging | AppImage (Linux), Persistent Storage bundle (Tails) | No Docker dependency |
| License | AGPL-3.0 for the app; the vendored engine keeps Apache-2.0 | PyMuPDF is AGPL; AGPL also keeps every edition open |

## 10. Open questions / to verify

- Does pywebview (GTK WebKit) run cleanly on Tails? Can Tails' Tor Browser reach a local page if we ever need it?
- Which open models produce reliable structured output for the agent at 7–14B size?
- Real CPU run times on Tails hardware.
- Best way to install Ollama into Tails Persistent Storage so it survives reboots.
- SearXNG: bundle a local instance (more private, more setup) or let users pick an instance?
- Archiving pages: store raw HTML, extracted text, or both? (Legal/copyright considerations for sharing archives.)
- Project name.
