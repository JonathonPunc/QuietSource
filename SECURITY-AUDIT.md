# Security audit: Quiet Source

**Date:** 2026-12-05
**Code reviewed:** working tree after commit d56d07b (plus uncommitted items 1–4 and the search fix)
**Type:** internal review by the development team. This is **not** an independent audit. See "Next steps".

## Status of fixes (updated 2026-12-05)

| Finding | Status |
|---|---|
| H1 Ollama cloud models | **Fixed.** Cloud models are refused for research and the clarify step, and never offered in the app. Docs explain `OLLAMA_NO_CLOUD=1`. |
| H2 Crash dumps | **Fixed** for every app process: main, sandboxed research, SearXNG. Verified: a protected process that crashes leaves no dump; an unprotected one did. The window's web-content process and the Ollama service can't be marked from the app, so the README recommends `Storage=none`. |
| M1 Sandbox reaches host sockets | **Fixed.** The sandbox gets its own mount namespace: `/run` and `/tmp/.X11-unix` are replaced with empty folders, and only its own working folder is put back. `selftest` checks the resolver, nscd, both D-Bus buses and Avahi are unreachable. |
| M2 Hostile files parsed with file access | **Mitigated.** PDFs from the web are **not read by default**. Turning them on shows a warning. Skipped PDFs are listed in the access notes, and a non-PDF copy is tried. HTML parsing (lxml) still runs with file access. A full parser sandbox is still on the to-do list. |
| M3 No auto-lock | **Fixed.** Locks after inactivity (default 15 minutes; 5 min to 2 hours or never in Settings). Enforced by the Python side, which drops the key from memory. The window clears what was on screen. |
| M4 Question and notes reach search engines | Open |
| M5 Supply chain | **Partly fixed.** SearXNG is pinned to a reviewed commit, and the bundle build refuses any other version. **To do before the first release:** sign release bundles (minisign or GPG, key kept offline), add a hash-pinned lockfile. |
| L1–L5 | Open |
| **H3 (found while verifying fixes)** The engine's URL safety check looked up every researched hostname with the system resolver | **Fixed.** Inside the sandbox the lookup always failed, so every page was rejected and only fallback copies were read: slower runs, fewer sources. On distros resolving through systemd-resolved, before the M1 fix, it would have sent every researched hostname to the user's normal DNS outside Tor. Behind Tor (socks5h) it now never resolves locally; it still rejects private IP addresses and local names. Verified: 0 of 9 pages rejected (was 14 of 14), run 22% faster. |

## Threat model

The app is for journalists and researchers who need private research. It must protect against:

| # | Adversary | What they want | What protects the user |
|---|---|---|---|
| A1 | Network observer (ISP, state, Wi-Fi operator) | What the user researches | Tor for all web traffic; network sandbox |
| A2 | Websites and search engines researched | Who is researching them | Tor; no identifying headers |
| A3 | Someone who seizes or steals the device | Past research | Encrypted vault; nothing unencrypted on disk |
| A4 | Hostile web content (pages, PDFs) | Run code, leak data, mislead the report | Network sandbox; escaped rendering; claim checking |
| A5 | Supply chain (tampered bundle or packages) | Backdoor the app | Checksums, pinned versions |

**Out of scope:**
- Malware already running as the user. It can read anything the user can.
- A compromised operating system.
- Tor itself being deanonymised.

## Method

- Read every module that handles the network, encryption, storage or untrusted content.
- **Network:** probed the sandbox from inside a real namespace. Checked direct connections, DNS, Unix sockets and D-Bus.
- **Window:** fuzzed the report renderer with 30 hostile Markdown/HTML payloads, then checked the output with an HTML parser.
- **Disk:** ran a real research job and listed every file written anywhere in home, `/tmp`, `/var/tmp`, `/dev/shm`, `/run/user` and the crash-dump folder during it. Also searched the system journal for the research topic.
- Checked the headers sent to websites, how Ollama models are accepted, crash-dump settings and the build scripts.

## What held up

- **No plaintext on disk during research.** The only file written during a full run was the encrypted run file. No caches, temp files or logs contained research content. Ollama's and Tor's logs contain no topics.
- **The report renderer resisted every injection attempt.** Across 30 payloads (script tags, event handlers, `javascript:` links, image beacons, `<base>`, forms, meta refresh, reference links, tables, marker abuse), no tag, attribute or live link got through.
- **No live links anywhere in the window.** Clicks never navigate; links can only be copied.
- **Sound vault design.**
  - The data key is AES-256-GCM, wrapped with an scrypt-derived key (N=2^17, r=8).
  - Each run's file is bound to its random name, so files can't be swapped.
  - The key passes to child processes over a pipe, never in a file or environment variable.
- **Direct connections and normal DNS are blocked** inside the sandbox; the selftest passes.
- **The app never identifies itself to websites as a research tool.** The upstream "GPT-Researcher" User-Agent is never sent.
- **The private search engine is only reachable inside the sandbox** and its caches are deleted after each run.

## Findings

Severity is for the stated threat model.

### H1. Ollama cloud models would send all research to ollama.com (High)

- **Problem:** Ollama runs outside the sandbox. Recent versions offer cloud models (names ending `-cloud`), which forward prompts to Ollama's servers. The app accepts any model that `/api/tags` lists, and the app window offers all of them.
- **Impact:** if a cloud model is installed, picking it sends every question, source text and report to a third party, with Tor or without. Ollama's cloud switch-off (`OLLAMA_NO_CLOUD`) is set by the Tails launcher, but not for the normal Linux Ollama service.
- **Fix:**
  - Refuse models that Ollama reports as remote or cloud.
  - Hide them from the model list.
  - Tell users to set `OLLAMA_NO_CLOUD=1` for the Ollama service.

### H2. Crash dumps can save decrypted research and the vault key (High)

- **Problem:** on systemd systems (Mint/Ubuntu included), crashes go to `systemd-coredump`, which ignores `ulimit -c 0`. On the test machine it is active and has stored dumps from other programs.
- **Impact:** a crash in the app, the PDF parser or the window process would save their memory, including decrypted reports and possibly the vault key, to `/var/lib/systemd/coredump`. That folder is readable by root and is kept for days.
- **Fix:**
  - Mark every app process as non-dumpable (`prctl(PR_SET_DUMPABLE, 0)`), so the kernel writes no dump at all.
  - The window's web-content process is a separate program the app can't mark, so the docs should also recommend `Storage=none` in `/etc/systemd/coredump.conf`.
  - Tails keeps nothing after shutdown, so it isn't affected.

### M1. The network sandbox can still reach the host's resolver and D-Bus (Medium)

- **Problem:** the sandbox isolates the network but shares the filesystem, so Unix sockets on the host are reachable from inside. A test from inside the sandbox reached:
  - systemd-resolved's resolver socket (`/run/systemd/resolve/io.systemd.Resolve`, world-writable). A lookup sent through it was answered by the host's normal DNS.
  - The D-Bus session and system buses.
  - Avahi.
- **Impact:** on distributions that resolve names through systemd-resolved's library (Fedora, Arch and others with `nss-resolve` in `/etc/nsswitch.conf`), any ordinary DNS lookup inside the sandbox would reveal the sites being researched to the user's ISP, outside Tor. On Mint and Ubuntu's default setup this path isn't used, which is why the selftest passes. D-Bus could also ask programs outside the sandbox to act, such as opening a browser.
- **Fix:**
  - Also create a private mount namespace, and mask the resolver, D-Bus and Avahi sockets inside it.
  - Add both checks to `selftest`.

### M2. Hostile files are parsed with full access to the user's files (Medium)

- **Problem:** PDFs and web pages from the internet are parsed by C libraries (MuPDF via PyMuPDF, lxml) in the research process. That process can't reach the network, but it can read and write everything the user can.
- **Impact:** a memory-corruption bug in a parser (MuPDF has had several) would let a crafted PDF run code as the user. That code could plant a backdoor, or wait for the next time the vault is unlocked.
- **Fix:**
  - Parse downloaded files in a separate, tightly restricted process: Landlock or bubblewrap with no filesystem access, plus seccomp.
  - Keep PyMuPDF updated.
  - This is the largest remaining hardening job.

### M3. The vault never locks itself (Medium)

- **Problem:** once unlocked, the app keeps the key in memory until the user clicks Lock or quits.
- **Impact:** a laptop seized or left open while the app runs gives full access to every saved run.
- **Fix:**
  - Lock automatically after a period of inactivity (default 15 minutes, adjustable).
  - Clear the displayed report when locking (Lock already does this).

### M4. The question and notes reach search engines; the app doesn't say so (Medium)

- **Problem:** Tor hides *who* is searching, not *what*. The research question, and the notes confirmed in the clarify step, shape the search queries the search engines and websites see. Notes are added to the question the research engine plans its searches from.
- **Impact:** a journalist might type a source's name or a confidential detail into a note, thinking it stays local.
- **Fix:**
  - Say plainly next to the question and the notes that their content is sent, in some form, to search engines.
  - Consider keeping notes out of search planning: use them only when writing and checking the report.

### M5. Supply chain: unsigned bundle, unpinned SearXNG, no hash-pinned lockfile (Medium)

- **Problems:**
  - The Tails bundle's `SHA256SUMS` sits inside the bundle. It catches copy errors, not tampering.
  - `install_searxng.sh` installs whatever is on SearXNG's main branch that day.
  - Python packages are pinned by version when bundling, but not by file hash.
- **Fix:**
  - Pin SearXNG to a reviewed commit.
  - Generate a hash-pinned lockfile (`pip-compile --generate-hashes`) and install with `--require-hashes`.
  - Sign release bundles (minisign or GPG) and publish the public key separately.

### L1. Inconsistent, outdated browser signatures (Low)

- **Problem:** pages are fetched with a 2023 Edge User-Agent; the fallbacks and leads send a bare `Mozilla/5.0`; retry-blocked sends Firefox 128. Python's TLS handshake doesn't match any of them.
- **Impact:** traffic is easy to spot as automated, and the mix makes one run's requests easier to link together.
- **Fix:**
  - Use one current Tor Browser User-Agent everywhere.
  - Matching the TLS fingerprint would need a browser-impersonating HTTP client; that's a separate decision.

### L2. Metadata the encryption doesn't hide (Low)

- **Problem:**
  - The number of run files, their sizes and modification times show how much research was done and when.
  - Ollama's journal entries record when the model was busy.
- **Fix:**
  - Document it.
  - Optionally pad run files to fixed size steps and set their timestamps to a constant.

### L3. Key-file parameters aren't bounds-checked (Low)

- **Problem:** the scrypt cost settings are read from `vault.key` as stored.
- **Impact:** someone able to edit the file could set them high enough to make unlocking hang or run out of memory (denial of service only; it can't weaken the encryption of the existing key).
- **Fix:** reject values outside a sane range.

### L4. Malformed claim markers can leave a stray closing tag (Low)

- **Problem:** a report containing broken private-use marker characters can produce an unmatched `</span>`.
- **Impact:** layout only, no script execution.
- **Fix:** strip markers that don't form a complete pair.

### L5. Passphrase strength (Low)

- **Problem:** the only rule is a 10-character minimum.
- **Fix:** add a strength hint, and suggest a generated passphrase of several random words.

### Action item for this machine

`~/QuietSource/runs` still holds **unencrypted** runs from Phase 0, before the vault existed. Delete it when you no longer need them. The app already warns about this at every start.

### Not a finding, but worth stating to users

- **Exports are unencrypted by design.** Exported files (reports, fact-check sheets) are written as plain files with owner-only permissions. Users should export only to encrypted storage.
- **Leaving Tor is opt-in.** "Retry blocked sources without Tor" deliberately leaves Tor after a confirmation. The confirmation already says the sites will see the VPN's or the user's IP address.

## Next steps

1. **Fix H1–H2, M1, M3, M4 and L1–L4.** These are small to medium changes.
2. **Plan the larger work:**
   - M2: a parser sandbox.
   - M5: a lockfile and signed releases, before the first public release.
3. **Publish the source with a `SECURITY.md`.** Give a private way to report vulnerabilities and a response-time commitment.
4. **Get an independent audit before marketing it on safety.**
   - The Open Technology Fund's Red Team Lab funds audits for internet-freedom tools.
   - OSTIF arranges audits for open-source projects.
   - Publish the auditor's report.
