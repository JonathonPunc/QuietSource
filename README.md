# Quiet Source

**Private, verifiable research for journalists, researchers and students.**

Ask a question; Quiet Source searches the web and your own documents, writes a report, and then **checks every claim in it against the sources**, showing you the exact words each claim rests on. Everything runs on your own computer: a local AI model, web traffic through Tor, and your research stored encrypted.

![The Quiet Source research form: Tor, local AI and vault status at the top, thoroughness choice, sources, your own search terms, and claim checking options](assets/screenshot.png)

- **Shows its work.** Every sentence is linked to the passage that supports it, machine-checked word for word. Invented or wrong citations are struck out or flagged in the text, and unsourced filler is marked.
- **Private by default.** A local AI model (no cloud), web searches and page fetches only through Tor inside a network sandbox, a private search engine, and an encrypted vault. Search engines and websites see your search terms but not who you are; your questions, reports and notes stay on your computer.
- **Built for checking.** A fact-check sheet, source types and commercial-interest flags, optional corroboration counts with confidence levels, and citations in APA, MLA, Chicago or AP style.
- **Runs on Linux and on [Tails](https://tails.net),** the amnesic operating system journalists use for sensitive work.

**Status: beta.** Tested on Linux Mint 22 and on Tails 7.18 (in a virtual machine). It's built by one developer and has had an internal security review ([SECURITY-AUDIT.md](SECURITY-AUDIT.md)), not yet an independent audit. Please report problems privately; see [SECURITY.md](SECURITY.md).

## Quick start (Linux Mint / Ubuntu / Debian)

You need a computer with 16 GB of RAM or more for the default model; a graphics card makes it much faster but isn't required.

```bash
sudo apt install git tor python3-venv python3-gi gir1.2-webkit2-4.1
```

```bash
git clone https://github.com/Quiet-Source/QuietSource.git quiet-source && cd quiet-source
```

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && ln -s /usr/lib/python3/dist-packages/gi "$(.venv/bin/python -c 'import site; print(site.getsitepackages()[0])')/gi"
```

Install [Ollama](https://ollama.com) (the local AI runner), then download the two models (about 5.5 GB):

```bash
ollama pull qwen3:8b && ollama pull nomic-embed-text
```

Install the private search engine (about 5 minutes), check the sandbox, and start the app:

```bash
./tools/install_searxng.sh && .venv/bin/python -m quietsource selftest && .venv/bin/python -m quietsource gui
```

The first time, the app asks you to choose a vault passphrase. **If you forget it, your saved research can't be recovered.**

For Tails, follow [tools/tails/TAILS.md](tools/tails/TAILS.md). For design notes, see [PLAN.md](PLAN.md).

## Setup in detail

System packages:

```bash
sudo apt install python3.12-venv tor
```

Ollama (local models). Review the script first if you like: https://ollama.com/install.sh

```bash
curl -fsSL https://ollama.com/install.sh | sh
```

Models (about 5 GB plus 300 MB):

```bash
ollama pull qwen3:8b
```

```bash
ollama pull nomic-embed-text
```

Python environment:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

## Private search engine (recommended)

Install a private SearXNG once (no Docker, no root; about 5 minutes):

```bash
./tools/install_searxng.sh
```

After that, web search uses it automatically. It's started fresh for each research run and stopped afterwards; at Maximum privacy it runs inside the network sandbox, so it can only reach the internet through Tor. It queries the engines that still answer over Tor: Yahoo, GMX, Bing, Encyclosearch, Mwmbl and Wiby. Each fails now and then depending on the Tor exit, so searches rotate over 8 Tor circuits and failed requests are retried on a new one. DuckDuckGo, Google, Brave, Qwant, Mojeek and Startpage are off because they block Tor. Wikipedia is off because SearXNG would have to send a contact address with every request. Yandex is off because Tor hides *who* is searching, not *what*.

Small indexes match loosely, so a query about microplastics can return dictionary pages for "main". Before any page is read, results that don't contain the query's specific words are dropped. The research trail records how many were dropped for each search.

## Desktop app

```bash
.venv/bin/python -m quietsource gui
```

Dark mode by default (switch with the Light mode button; text size with A− / A+). The window is a local page with no web server and no open port; it can't load anything from the internet, and links in reports are copied (for Tor Browser) rather than opened.

The app uses your system's GTK and WebKit. On Mint/Ubuntu these are usually installed already (`python3-gi`, `gir1.2-webkit2-4.1`); link the bindings into the venv once:

```bash
ln -s /usr/lib/python3/dist-packages/gi .venv/lib/python3.12/site-packages/gi
```

## Run from the terminal

First check the sandbox can't leak (needs Tor running):

```bash
.venv/bin/python -m quietsource selftest
```

Maximum privacy (default): local model, DuckDuckGo through Tor, inside a network sandbox where nothing but Tor and Ollama can be reached. Fails closed if Tor isn't running. The first run asks you to create a vault passphrase.

```bash
.venv/bin/python -m quietsource research "What is known about microplastics in drinking water?" --search duckduckgo
```

Your own documents only (the sandbox then has no internet route at all):

```bash
.venv/bin/python -m quietsource research "Summarise what these files say about X" --search off --docs ~/path/to/folder
```

Academic sources (OpenAlex, arXiv, Semantic Scholar, PubMed Central):

```bash
.venv/bin/python -m quietsource research "Effects of sleep on memory" --search academic
```

## Saved research

Runs are stored encrypted in `~/QuietSource/vault/` (AES-256-GCM, key derived from your passphrase with scrypt). File names are random, so they don't reveal topics.

| Command | What it does |
|---|---|
| `list` | List saved runs |
| `show ID` | Print the report (`--part sources`, `manifest` or `access` for the rest) |
| `export ID FOLDER` | Write plain, **unencrypted** copies to a folder |
| `delete ID` | Delete one run |
| `wipe` | Destroy the vault key and every run (asks you to type WIPE) |

## Verifying a download

Release bundles are signed with the project's release key:

- Key: `keys/release-signing-key.asc` ("Quiet Source releases"; it also carries the project's earlier name, "Automated Research releases")
- Fingerprint: `DF3A FC11 1610 1B56 36EA  89E6 2B46 91E5 CEBC 059C`

Check the fingerprint against a second, independent place where it's published before trusting a bundle. See `tools/tails/TAILS.md`, step 6.

## Tails

To run it from a Tails USB stick (everything through Tor, nothing left on the computer), build an offline bundle here and install it in Tails' Persistent Storage. Step-by-step guide: [tools/tails/TAILS.md](tools/tails/TAILS.md).

```bash
tools/tails/build_bundle.sh ~/quiet-source-tails qwen3:8b nomic-embed-text
```

On Tails, the vault and settings live in `~/Persistent/QuietSource`, Tails itself enforces Tor (so the app's sandbox isn't used), and the app warns if Persistent Storage isn't unlocked.

## Privacy levels

| `--level` | Model | Network |
|---|---|---|
| `maximum` (default) | Local only | Tor required, inside a network sandbox (on Tails, Tails itself enforces Tor) |
| `balanced` | Local only | Direct, so use a VPN with its kill switch on; or pass `--proxy` |
| `convenience` | Cloud allowed with `--allow-cloud` | Direct unless `--proxy` |

## Sources that still won't load over Tor

Fallbacks now cover PDFs too. If some sources still refuse Tor, you can fetch just those **without Tor**, after a clear warning that those sites will see your VPN's IP (or yours), and re-check the report's weaker claims:

```bash
.venv/bin/python -m quietsource retry-blocked RUN_ID
```

In the app: Access notes tab → "Retry blocked sources without Tor…". The report gets a dated note saying what was fetched this way.

## Evidence checking

After the report is written, every claim in it is checked against the saved sources:

- The local model picks the passage that supports (or contradicts) the claim and copies the exact words; **code then verifies those words really are in the source**, and every figure in them must match exactly. A quote that can't be found counts as no evidence.
- Each claim is marked **supported**, **partly supported**, **contradicted** or **not supported**, and flagged if the evidence is in a different source from the one it cites.
- In the app, click any underlined sentence to see the evidence. `show ID --part factcheck` prints the editor's fact-check sheet; `--no-check` skips checking.
- Problems are marked **in the sentence itself**:
  - Invented citations are struck through.
  - A citation whose source doesn't back the sentence gets ⚠.
  - Unsourced generalities are tagged "unsourced".
  - Evidence that rests only on a source with a commercial interest is noted.

### Source flags

Every source gets a type (official, academic, news, reference, NGO, forum, company). A source is also **flagged** when it:
- sells related products,
- uses affiliate links,
- is sponsored or paid content, or
- is a press release.

A flag is a reason to find a second source, not proof the page is wrong. When the checker picks evidence, flagged sources and weaker source types lose ties to better ones.

### Corroboration and confidence (optional)

Tick **"Count independent sources for each claim"** in the app, or use `--corroborate`. For each supported claim, the checker looks for the same fact in the *other* sources and verifies each quote the same way.

A second source only counts as **independent** if:
- it comes from a different organisation, and
- its wording isn't a copy of a source already counted.

So Wikipedia mirrors, or one press release reprinted by ten sites, count as one source. Each claim gets a confidence level:
- **High:** 2+ independent sources including an official, academic or news one, or 3+ of any kind.
- **Medium:** 2 independent sources, or one strong source.
- **Low:** a single weaker or flagged source.
- **Disputed:** a source contradicts it.

Partly supported claims drop one level. This adds a few minutes.

### Clarify the question first (optional)

Tick **"Clarify the question first"**. Before any searching, the local model suggests:
- what names, products or model numbers most likely refer to,
- what's worth settling (time period, country),
- a sharper question, and
- search terms.

Nothing is searched, and the suggestions come from the model's own knowledge, so they can be wrong. Only what you tick or pick is used. Confirmed meanings steer the research as notes.

From the terminal:
```
python -m quietsource clarify "your question"
python -m quietsource research "your question" --note "XT2451-2 is a Motorola phone"
```

## Leads (unverified)

With `--depth deep` (or `--leads`), the app also reads public forum posts (Hacker News, Lemmy, and Reddit / Stack Exchange / forums via search; Reddit through the Wayback Machine) and pulls out specific, checkable claims. Each is marked **corroborated**, **contradicted** or **unverified** against the research sources. They're tips, not facts, and are kept separate from the report. Ranked by specificity and relevance, never popularity; `show ID --part leads --all` (or "Show all" in the app) lists every one. No usernames or post histories are stored.

## Exports

`export ID FOLDER` writes the report, fact-check sheet (Markdown and CSV), leads, research trail and reference lists in APA, MLA, Chicago and AP style. References use only what was captured (title, site, address, date read) and say "n.d." rather than invent authors or dates.

## Sites that block Tor

When a page is blocked (403, anti-bot page, connection failure), the app tries Europe PMC, an open-access copy via OpenAlex, the Wayback Machine, then one fresh Tor circuit. Every report ends with **Access notes** listing what was read from another copy and what couldn't be read at all. It never solves CAPTCHAs or evades bot detection.

## Security protections

- **Only local AI.** Ollama "cloud" models (names ending `-cloud`) would send everything to ollama.com, so the app refuses them and never lists them. To switch Ollama's cloud features off entirely, add `Environment="OLLAMA_NO_CLOUD=1"` to the Ollama service (`sudo systemctl edit ollama`), then restart it. The Tails launcher already does this.
- **No crash dumps.** The app's processes are marked so the system never saves their memory if they crash. The app can't mark the window's web engine or the Ollama service, so on a machine you research on, also turn crash dumps off: set `Storage=none` under `[Coredump]` in `/etc/systemd/coredump.conf`.
- **Sandbox.** Research runs with no network except Tor and local services. It also has its own view of `/run`, so the system DNS resolver, D-Bus, Avahi, your GPG and keyring agents and the display are out of reach. `python -m quietsource selftest` checks all of this.
- **PDFs from the web are off by default.** They're read by a C library (MuPDF), and a crafted PDF could exploit it. Turn them on per research with "Read PDF files from the web" (or `--read-pdfs`). Skipped PDFs are listed in the access notes, and a non-PDF copy is tried instead. Your own documents are always read.
- **Auto-lock.** The vault locks after 15 minutes without activity. Change this under Settings (5 minutes to 2 hours, or never). Locking removes the key from memory. Research that's already running finishes and is saved.
- **SearXNG is pinned** to a reviewed version. Upgrade only by changing `PIN` in `tools/install_searxng.sh` after testing.

See [SECURITY-AUDIT.md](SECURITY-AUDIT.md) for the full internal audit and what's still open.

## Checks

```bash
python3 -m unittest discover -s tests -t .
```

```bash
python3 tools/audit_hosts.py
```

## Known limits

- The sandbox needs unprivileged user namespaces (on by default on Mint/Ubuntu/Debian).
- A SearXNG instance you run yourself (via `--searx-url`) is outside the sandbox: set its own outgoing proxy to Tor. The app's private SearXNG doesn't need this.
- Many publishers block Tor; check each report's Access notes.
- Claim checking uses a small local model: it's conservative (it prefers "not supported" to a false "contradicted"), but always read the evidence before relying on a verdict.
- Leads add several minutes and depend on forums being reachable over Tor.

## Licence

Quiet Source is free software under the **GNU Affero General Public License v3.0** (see [LICENSE](LICENSE)). You can use, study, change and share it; if you distribute it, or run a changed version for others over a network, you must share your source under the same licence.

- `engine/gpt_researcher/` is a modified copy of [GPT Researcher](https://github.com/assafelovic/gpt-researcher), under the Apache License 2.0 ([engine/LICENSE](engine/LICENSE)); our changes are listed in [engine/UPSTREAM.md](engine/UPSTREAM.md).
- PDF reading uses PyMuPDF (AGPL-3.0). Other dependencies are under permissive licences (MIT, BSD, Apache-2.0, MPL-2.0).

