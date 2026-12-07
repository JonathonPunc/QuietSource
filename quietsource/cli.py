"""Command line for Quiet Source.

    python -m quietsource research "What is known about X?" --search duckduckgo
    python -m quietsource list
    python -m quietsource show <id>
    python -m quietsource selftest
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from . import privacy, sandbox, search_options
from .presets import DEFAULT_DEPTH, DEPTHS
from .privacy import PrivacyError, RunSettings
from .resilience import NothingFoundError
from .evidence.export import (factcheck_csv, factcheck_markdown, leads_markdown,
                              references, source_types)
from .evidence.claims import strip_markers
from .evidence.passages import content_hash
from .vault import DEFAULT_DIR, Vault, VaultError

ENV_KEY_FD = "QS_KEY_FD"
ENV_PASSPHRASE = "QS_VAULT_PASSPHRASE"  # for automated tests only
OLD_PLAINTEXT_RUNS = Path.home() / "AutomatedResearch" / "runs"  # Phase 0, before the vault


# ------------------------------------------------------------------ args

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="quietsource",
        description="Private research agent. Defaults: local model, Tor, encrypted storage.",
    )
    p.add_argument("--vault", type=Path, default=DEFAULT_DIR, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser(
        "research", help="Research a question",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Search syntax for --terms:" + search_options.SYNTAX_HELP
        + "\n\nExamples:\n"
        '  --terms \'"water treatment plant" microplastics\' --terms "site:epa.gov microplastics"\n'
        "  --since 6m        (also 7d, 4w, 2y)\n"
        "  --from 2023 --to 2024-06\n",
    )
    r.add_argument("question", help="What to research")
    r.add_argument("--depth", choices=list(DEPTHS), default=DEFAULT_DEPTH,
                   help="How thorough: " + "; ".join(f"{d.name} = {d.description}" for d in DEPTHS.values()))
    r.add_argument("--level", choices=privacy.LEVELS, default="maximum",
                   help="Privacy level (default: maximum = local model + Tor + sandbox)")
    r.add_argument("--model", default="ollama:qwen3:8b",
                   help="provider:model, e.g. ollama:qwen3:8b (default)")
    r.add_argument("--embedding", default="ollama:nomic-embed-text",
                   help="Embedding model, provider:model")
    r.add_argument("--search", choices=[*privacy.FREE_SEARCH, "off"], default=None,
                   help="searx (default: your private SearXNG if installed, else "
                        "duckduckgo), duckduckgo, academic, or off (documents only)")
    r.add_argument("--searx-url", default=os.environ.get("SEARX_URL"),
                   help="SearXNG address, e.g. http://127.0.0.1:8888")
    r.add_argument("--terms", action="append", metavar="TERMS",
                   help="Your own search terms, searched as written (repeat for several). "
                        "Supports \"exact phrase\", -exclude, site:, filetype:, OR")
    r.add_argument("--from", dest="date_from", metavar="DATE",
                   help="Only sources from this date: 2024, 2024-03 or 2024-03-15")
    r.add_argument("--to", dest="date_to", metavar="DATE", help="Only sources up to this date")
    r.add_argument("--since", metavar="AGE", help="Only recent sources: 7d, 4w, 6m, 2y")
    r.add_argument("--docs", type=Path, help="Folder of your own documents to research")
    r.add_argument("--no-check", dest="check_claims", action="store_false",
                   help="Skip checking each claim against the sources (faster)")
    r.add_argument("--read-pdfs", action="store_true",
                   help="Also read PDF files from the web. Off by default: PDFs are parsed "
                        "by a C library, and a deliberately crafted PDF could exploit it. "
                        "Your own documents (--docs) are always read.")
    r.add_argument("--corroborate", action="store_true",
                   help="For each supported claim, count how many independent sources state "
                        "it and rate confidence (slower)")
    r.add_argument("--note", action="append", metavar="FACT",
                   help="Something you've confirmed, used to steer the research, e.g. "
                        "'XT2451-2 is the Motorola Moto G Power 2024' (repeat for several)")
    lg = r.add_mutually_exclusive_group()
    lg.add_argument("--leads", dest="leads", action="store_true", default=None,
                    help="Also look for unverified leads on public forums (on for --depth deep)")
    lg.add_argument("--no-leads", dest="leads", action="store_false")
    r.add_argument("--proxy", help=f"Proxy for all web traffic (maximum default: "
                                    f"{privacy.DEFAULT_TOR_PROXY})")
    r.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    r.add_argument("--num-ctx", type=int, default=16384,
                   help="Ollama context window in tokens (default 16384)")
    r.add_argument("--openai-base-url",
                   help="Local OpenAI-compatible server (llama.cpp, LM Studio), "
                        "used with --model openai:<name>")
    r.add_argument("--allow-cloud", action="store_true",
                   help="Allow cloud models (only with --level convenience)")

    c = sub.add_parser("clarify", help="Before researching: suggest a sharper question, what "
                                       "names refer to, and search terms (local model only, "
                                       "nothing is searched)")
    c.add_argument("question")
    c.add_argument("--model", default="ollama:qwen3:8b")
    c.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    c.add_argument("--json", action="store_true", help="Print JSON")
    sub.add_parser("list", help="List saved research runs")
    s = sub.add_parser("show", help="Print a saved run")
    s.add_argument("id")
    s.add_argument("--part", choices=["report", "claims", "leads", "factcheck", "sources",
                                      "trail", "manifest", "access"], default="report")
    s.add_argument("--all", action="store_true", help="With --part leads: show every lead")
    s.add_argument("--style", choices=["apa", "mla", "chicago", "ap"],
                   help="Print the reference list in this style")
    e = sub.add_parser("export", help="Write a run to a folder as plain (unencrypted) files")
    e.add_argument("id")
    e.add_argument("folder", type=Path)
    d = sub.add_parser("delete", help="Delete one saved run")
    d.add_argument("id")
    rb = sub.add_parser("retry-blocked",
                        help="Fetch sources that blocked Tor WITHOUT Tor (they see your "
                             "VPN's or your IP), then re-check claims")
    rb.add_argument("id")
    rb.add_argument("--proxy", help="Send the retry through this proxy (e.g. your VPN's)")
    rb.add_argument("--yes", action="store_true", help="Don't ask for confirmation")
    rb.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    sub.add_parser("wipe", help="Destroy the vault key and every saved run")
    sub.add_parser("gui", help="Open the desktop app")
    t = sub.add_parser("selftest", help="Check the network sandbox can't leak")
    t.add_argument("--proxy", default=privacy.DEFAULT_TOR_PROXY)
    t.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    return p.parse_args(argv)


def settings_from_args(a: argparse.Namespace) -> RunSettings:
    from . import searxng
    search = a.search or ("searx" if a.searx_url or searxng.installed() else "duckduckgo")
    return RunSettings(
        level=a.level, model=a.model, embedding=a.embedding, search=search,
        searx_url=a.searx_url, docs=a.docs.expanduser().resolve() if a.docs else None,
        proxy=a.proxy, ollama_url=a.ollama_url, num_ctx=a.num_ctx,
        openai_base_url=a.openai_base_url, allow_cloud=a.allow_cloud, depth=a.depth,
        search_options=search_options.build(a.terms, a.date_from, a.date_to, a.since),
        check_claims=a.check_claims, leads=a.leads,
        corroborate=a.corroborate and a.check_claims, read_pdfs=a.read_pdfs,
        notes=[n.strip() for n in a.note or [] if n.strip()],
    )


# ----------------------------------------------------------------- vault

def _passphrase(confirm: bool) -> str:
    if os.environ.get(ENV_PASSPHRASE):
        return os.environ[ENV_PASSPHRASE]
    if not sys.stdin.isatty():
        raise VaultError("Need a terminal to ask for the vault passphrase.")
    pw = getpass.getpass("Vault passphrase: ")
    if confirm and getpass.getpass("Repeat passphrase: ") != pw:
        raise VaultError("Passphrases don't match.")
    return pw


def open_vault(root: Path, create_ok: bool) -> Vault:
    v = Vault(root)
    if os.environ.get(ENV_KEY_FD):  # inside the sandbox: key comes from the parent
        fd = int(os.environ.pop(ENV_KEY_FD))
        with os.fdopen(fd, "rb") as f:
            v.use_key(f.read(32))
        return v
    if v.exists():
        v.unlock(_passphrase(confirm=False))
    elif create_ok:
        print(f"Creating an encrypted vault at {root}.\n"
              "Choose a passphrase. If you forget it, your saved research can't be recovered.")
        v.create(_passphrase(confirm=True))
    else:
        raise VaultError(f"No vault yet at {root}. Run a research first.")
    return v


# -------------------------------------------------------------- research

def check_ollama_models(s: RunSettings) -> None:
    needed = [m.split(":", 1)[1] for m in (s.model, s.embedding) if m.startswith("ollama:")]
    if not needed:
        return
    try:
        installed, cloud = privacy.ollama_models(s.ollama_url)
    except OSError as exc:
        raise PrivacyError(
            f"Ollama isn't running at {s.ollama_url} ({exc}). Start it with: ollama serve"
        ) from exc
    for m in needed:
        privacy.require_local_model(m, installed, cloud)
    missing = [m for m in needed if m not in installed]
    if missing:
        raise PrivacyError(
            "Model(s) not installed: " + ", ".join(missing)
            + ". Install with: " + "; ".join(f"ollama pull {m}" for m in missing)
        )


def _endpoint(name: str, url: str | None) -> sandbox.Endpoint | None:
    if not url:
        return None
    u = urlparse(url)
    if (u.hostname or "") not in privacy.LOCALHOSTS:
        raise PrivacyError(f"{name} must be on this machine to use the sandbox: {url}")
    port = u.port or (443 if u.scheme == "https" else 80)
    return sandbox.Endpoint(name=name, host="127.0.0.1", port=port)


def sandbox_endpoints(s: RunSettings) -> list[sandbox.Endpoint]:
    eps = [
        _endpoint("proxy", s.proxy),
        _endpoint("ollama", s.ollama_url),
        _endpoint("openai", s.openai_base_url),
        # A managed SearXNG runs inside the sandbox, so it needs no relay.
        _endpoint("searx", s.searx_url) if s.search == "searx" and not s.searx_managed else None,
    ]
    return [e for e in eps if e]


def use_sandbox(s: RunSettings) -> bool:
    # Tails already forces everything through Tor at the OS level.
    return s.level == "maximum" and not privacy.is_tails()


def wants_leads(s: RunSettings) -> bool:
    if s.search == "off":
        return False
    return s.depth == "deep" if s.leads is None else s.leads


async def do_research(s: RunSettings, question: str) -> dict:
    # Import only after the environment has been locked down.
    sys.path.insert(0, str(privacy.ENGINE_DIR))
    from gpt_researcher import GPTResearcher
    from gpt_researcher.scraper import scraper as engine_scraper

    from . import fallbacks, resilience
    from .evidence import trail

    trail.reset()
    trail.event("start", question=question, depth=s.depth, search=s.search)
    resilience.install()
    search_options.install()
    resilience.reset()
    fallbacks.reset()
    engine_scraper.FALLBACK_FILTER = fallbacks.is_blocked
    engine_scraper.FALLBACK_HOOK = fallbacks.recover
    engine_scraper.READ_PDFS = fallbacks.READ_PDFS = s.read_pdfs
    if not s.read_pdfs:
        print("PDF files from the web won't be read (turn on with --read-pdfs).")
    from gpt_researcher.retrievers.searx import searx as engine_searx
    from . import relevance
    engine_searx.RESULT_FILTER = relevance.filter_results

    started = datetime.now(timezone.utc)
    query = question
    if s.notes:  # facts the user confirmed in the clarify step
        query += "\n\nThe user has confirmed: " + "; ".join(s.notes)
        trail.event("notes", notes=s.notes)
    researcher = GPTResearcher(query=query, report_source=privacy.report_source(s),
                               report_type=DEPTHS[s.depth].report_type, verbose=True)
    await researcher.conduct_research()
    sources = researcher.get_research_sources()
    trail.event("sources_read", read=len(sources), found=len(researcher.get_source_urls()))
    if not sources and s.search != "off":
        failed = resilience.failures()
        detail = (f" {len(failed)} searches failed even after retries on fresh Tor circuits."
                  if failed else "")
        raise resilience.NothingFoundError(
            "No sources could be read, so no report was written." + detail
            + " Tor or the search services may be having trouble: try again in a few "
            "minutes, or use --search academic / a SearXNG instance.")
    from . import citations

    fit = {"trimmed": False}
    if s.model.startswith("ollama:"):
        researcher.context, fit = citations.fit_context(
            researcher.context, s.num_ctx, int(researcher.cfg.smart_token_limit))
        if fit["trimmed"]:
            print(f"Trimmed research material from ~{fit['material_tokens']} to "
                  f"~{fit['budget_tokens']} tokens to fit the model's context window.")
    report = await researcher.write_report()
    known = list(researcher.get_source_urls()) + [x.get("url", "") for x in sources]
    known += [a["source_url"] for a in fallbacks.attempts() if a.get("source_url")]
    cite = citations.check(report, known, [x.get("raw_content", "") for x in sources])
    if cite["unknown"]:
        print(f"WARNING: {len(cite['unknown'])} of {cite['cited']} cited links don't appear in "
              "any source found (possibly invented). Flagged at the top of the report.")
    if cite["secondhand"]:
        print(f"Note: {len(cite['secondhand'])} cited links are second-hand (mentioned in a "
              "source, not read). Flagged at the top of the report.")
    report = citations.warning_block(cite) + report
    access = fallbacks.attempts()
    report += fallbacks.gaps_markdown(access)
    if desc := s.search_options.describe():
        report += f"\n\n*Search settings: {desc}.*\n"
    trail.event("report_written", words=len(report.split()))

    claims_out, claims_summary, leads_out = [], None, None
    can_check = s.model.startswith("ollama:")
    if (s.check_claims or wants_leads(s)) and not can_check:
        s.warnings.append("Claim checking and leads need a local Ollama model; skipped.")
    if can_check:
        from .evidence import checker, claims as claims_mod
        judge = checker.Judge(s.model, s.ollama_url, s.num_ctx)
        if s.check_claims:
            report, found = claims_mod.extract(report)
            print(f"Checking {len(found)} claims against {len(sources)} sources…")
            claims_out = checker.check_claims(found, sources, judge)
            claims_summary = checker.summary(claims_out)
            trail.event("claims_checked", **claims_summary)
            print("Claim check: " + ", ".join(f"{v} {k.replace('_', ' ')}"
                                               for k, v in claims_summary.items()
                                               if v and k != "total"))
            if s.corroborate:
                print("Looking for each supported claim in other, independent sources…")
                corro = checker.corroborate(claims_out, sources, judge)
                claims_summary["corroboration"] = corro
                trail.event("corroborated", **corro)
                print(f"Corroboration: {corro['corroborated']} claims in 2+ independent "
                      f"sources, {corro['single_source']} single-source "
                      f"(confidence: {corro['high']} high, {corro['medium']} medium, "
                      f"{corro['low']} low)")
    from .evidence import enforce
    report, enforced = enforce.apply(report, cite, claims_out)
    if claims_summary is not None:
        claims_summary["filler"] = enforced["filler"]
    if any(enforced.values()):
        print("Marked in the report: " + ", ".join(f"{v} {k.replace('_', ' ')}"
                                                  for k, v in enforced.items() if v))
    if can_check:
        if wants_leads(s):
            from .evidence import leads as leads_mod
            print("Looking for leads on public forums…")
            leads_out = leads_mod.find_leads(question, s.search_options.terms, sources, judge)
            trail.event("leads", found=len(leads_out["leads"]), posts=leads_out["posts_read"])
            print(f"Leads: {len(leads_out['leads'])} specific claims from "
                  f"{leads_out['posts_read']} posts")

    return {
        "manifest": {
            "question": question,
            "started": started.isoformat(),
            "finished": datetime.now(timezone.utc).isoformat(),
            "level": s.level, "model": s.model, "embedding": s.embedding,
            "depth": s.depth, "search": s.search, "proxy": bool(s.proxy),
            "search_terms": s.search_options.terms,
            "date_from": s.search_options.date_from, "date_to": s.search_options.date_to, "documents": bool(s.docs),
            "sandboxed": sandbox.in_sandbox(), "tails": privacy.is_tails(),
            "source_urls": researcher.get_source_urls(),
            "warnings": s.warnings,
            "citation_check": cite,
            "context_fit": fit,
            "claims_summary": claims_summary,
            "corroborate": s.corroborate,
            "read_pdfs": s.read_pdfs,
            "notes": s.notes,
            "citations_marked": enforced,
        },
        "report": report,
        "sources": sources,
        "access": access,
        "search_failures": resilience.failures(),
        "claims": claims_out,
        "leads": leads_out,
        "source_types": source_types(sources),
        "source_hashes": {x.get("url", ""): content_hash(x.get("raw_content", ""))
                          for x in sources},
        "trail": trail.events(),
    }


def cmd_research(args: argparse.Namespace, argv: list[str]) -> int:
    try:
        settings = settings_from_args(args)
    except ValueError as exc:
        raise PrivacyError(str(exc)) from None
    s = privacy.validate(settings)
    check_ollama_models(s)
    if s.model.startswith("ollama:") and not sandbox.in_sandbox():
        from .resources import memory_warning
        if warn := memory_warning(s.model, s.ollama_url):
            print(f"WARNING: {warn}", file=sys.stderr)
    vault = open_vault(args.vault, create_ok=True)

    if use_sandbox(s) and not sandbox.in_sandbox():
        print("Starting network sandbox: only Tor and local services are reachable.")
        r, w = os.pipe()
        os.write(w, vault.key)
        os.close(w)
        os.environ[ENV_KEY_FD] = str(r)
        try:
            return sandbox.run_sandboxed(argv, sandbox_endpoints(s), pass_fds=(r,))
        finally:
            os.environ.pop(ENV_KEY_FD, None)
            os.close(r)

    privacy.apply_environment(s)
    print(f"Privacy level: {s.level}"
          + ("  (Tails)" if privacy.is_tails() else "")
          + ("  (sandboxed)" if sandbox.in_sandbox() else ""))
    print(f"Model: {s.model}   Depth: {s.depth}   Search: {s.search}   "
          f"Proxy: {s.proxy or 'none'}")
    for w in s.warnings:
        print(f"WARNING: {w}", file=sys.stderr)

    searx = None
    if s.searx_managed:
        from . import searxng
        searx = searxng.Instance(proxy=s.proxy)
        os.environ["SEARX_URL"] = s.searx_url = searx.url
        print("Started private SearXNG" + (" (through Tor)" if s.proxy else ""))
    try:
        record = asyncio.run(do_research(s, args.question))
    finally:
        if searx:
            searx.stop()
    run_id = vault.save(record)
    print(f"\nSaved (encrypted) as run {run_id}. View it with: "
          f"python -m quietsource show {run_id}")
    return 0


# ------------------------------------------------------------- self-test

def selftest_inside(proxy: str, ollama_url: str) -> int:
    import socket

    import requests

    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))

    for host, port in (("1.1.1.1", 443), ("9.9.9.9", 53), ("8.8.8.8", 80)):
        try:
            socket.create_connection((host, port), timeout=3).close()
            check(f"direct connection to {host}:{port} is blocked", False, "it connected!")
        except OSError as exc:
            check(f"direct connection to {host}:{port} is blocked", True, exc.strerror or str(exc))
    try:
        socket.getaddrinfo("example.com", 443)
        check("DNS lookups outside Tor are blocked", False, "it resolved!")
    except OSError as exc:
        check("DNS lookups outside Tor are blocked", True, str(exc))
    run_user = f"/run/user/{os.getuid()}"
    for name, path in (("the system DNS resolver (systemd-resolved)",
                        "/run/systemd/resolve/io.systemd.Resolve"),
                       ("the name-service cache (nscd)", "/run/nscd/socket"),
                       ("D-Bus (system)", "/run/dbus/system_bus_socket"),
                       ("D-Bus (your session)", f"{run_user}/bus"),
                       ("Avahi (local network discovery)", "/run/avahi-daemon/socket")):
        try:
            u = socket.socket(socket.AF_UNIX)
            u.settimeout(2)
            u.connect(path)
            u.close()
            check(f"{name} is unreachable", False, f"{path} connected!")
        except OSError as exc:
            check(f"{name} is unreachable", True, exc.strerror or str(exc))
    try:
        s = requests.Session()
        s.trust_env = False
        s.get("https://check.torproject.org/api/ip", timeout=5)
        check("a library ignoring proxy settings can't get out", False, "request succeeded!")
    except requests.RequestException as exc:
        check("a library ignoring proxy settings can't get out", True, type(exc).__name__)
    try:
        r = requests.get("https://check.torproject.org/api/ip", timeout=30,
                         proxies={"http": proxy, "https": proxy})
        check("traffic through Tor works and exits via Tor", r.json().get("IsTor") is True,
              f"exit IP {r.json().get('IP')}")
    except (requests.RequestException, ValueError) as exc:
        check("traffic through Tor works and exits via Tor", False, str(exc))
    try:
        with urllib.request.urlopen(f"{ollama_url}/api/tags", timeout=5) as r:
            check("local Ollama is reachable", r.status == 200)
    except OSError as exc:
        check("local Ollama is reachable", False, str(exc))

    ok = all(results)
    print("\nSandbox OK: nothing can leave except through Tor." if ok
          else "\nSandbox check FAILED. Don't use Maximum mode until this is fixed.")
    return 0 if ok else 1


def cmd_selftest(args: argparse.Namespace, argv: list[str]) -> int:
    if sandbox.in_sandbox():
        return selftest_inside(args.proxy, args.ollama_url)
    privacy.check_proxy_reachable(args.proxy)
    eps = [_endpoint("proxy", args.proxy), _endpoint("ollama", args.ollama_url)]
    return sandbox.run_sandboxed(argv, eps)


# ----------------------------------------------------------------- vault commands

def cmd_list(args, argv) -> int:
    runs = open_vault(args.vault, create_ok=False).list()
    if not runs:
        print("No saved runs.")
    for run_id, m in runs:
        print(f"{run_id}  {m.get('started', '')[:16].replace('T', ' ')}  {m.get('question', '')}")
    return 0


def cmd_show(args, argv) -> int:
    rec = open_vault(args.vault, create_ok=False).load(args.id)
    q = rec.get("manifest", {}).get("question", "")
    if args.style:
        print(references(rec.get("sources") or [], args.style, rec["manifest"].get("started")))
    elif args.part == "report":
        summ = rec.get("manifest", {}).get("claims_summary")
        if summ:
            print("Claim check: " + ", ".join(f"{v} {k.replace('_', ' ')}"
                                              for k, v in summ.items() if v) + "\n")
        print(strip_markers(rec.get("report", "")))
    elif args.part == "factcheck":
        print(factcheck_markdown(rec.get("claims") or [], q))
    elif args.part == "leads":
        leads = (rec.get("leads") or {}).get("leads", [])
        print(leads_markdown(leads, q, args.all) if leads else "No leads in this run.")
    else:
        part = rec.get(args.part)
        print(part if isinstance(part, str) else json.dumps(part, indent=2, default=str))
    return 0


def cmd_export(args, argv) -> int:
    rec = open_vault(args.vault, create_ok=False).load(args.id)
    folder = args.folder.expanduser()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_export(rec, folder)
    for f in folder.iterdir():
        os.chmod(f, 0o600)
    print(f"Exported to {folder}. These files are NOT encrypted by this app.")
    return 0


def write_export(rec: dict, folder: Path) -> None:
    q = rec.get("manifest", {}).get("question", "")
    (folder / "report.md").write_text(strip_markers(rec.get("report", "")))
    for part in ("sources", "manifest", "access", "claims", "trail"):
        (folder / f"{part}.json").write_text(json.dumps(rec.get(part), indent=2, default=str))
    if rec.get("claims"):
        (folder / "factcheck.md").write_text(factcheck_markdown(rec["claims"], q))
        (folder / "factcheck.csv").write_text(factcheck_csv(rec["claims"]))
    leads = (rec.get("leads") or {}).get("leads", [])
    if leads:
        (folder / "leads.md").write_text(leads_markdown(leads, q, show_all=True))
    for style in ("apa", "mla", "chicago", "ap"):
        (folder / f"references-{style}.md").write_text(
            references(rec.get("sources") or [], style, rec.get("manifest", {}).get("started")))


def cmd_retry_blocked(args, argv) -> int:
    import requests

    from . import fallbacks
    from .evidence import checker
    from .evidence.export import source_types

    vault = open_vault(args.vault, create_ok=False)
    rec = vault.load(args.id)
    blocked = [a for a in rec.get("access") or [] if not a.get("recovered_via")
               and a.get("reason") != fallbacks.PDF_OFF_REASON]  # not blocked by Tor
    if not blocked:
        print("Nothing to retry: every blocked source was already recovered.")
        return 0
    print(f"{len(blocked)} sources blocked Tor:")
    for a in blocked:
        print(f"  - {a['url']}")
    print("\nRetrying WITHOUT Tor means these websites will see the IP address you connect "
          "from: your VPN's if it's on, otherwise your own. Make sure your VPN and its kill "
          "switch are on.")
    if not args.yes:
        if not sys.stdin.isatty() or input("Continue? Type yes: ").strip().lower() != "yes":
            print("Cancelled. Nothing was fetched.")
            return 1

    http = requests.Session()
    http.trust_env = False  # never through leftover proxy variables
    http.headers["User-Agent"] = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) "
                                  "Gecko/20100101 Firefox/128.0")
    if args.proxy:
        http.proxies = {"http": args.proxy, "https": args.proxy}
    via = "direct retry (" + ("your proxy" if args.proxy else "not via Tor") + ")"
    new_sources = []
    for a in blocked:
        try:
            got = fallbacks._page_text(http.get(a["url"], timeout=30))
        except requests.RequestException as exc:
            print(f"  still blocked: {a['url']} ({type(exc).__name__})")
            continue
        if not got or len(got[0]) < fallbacks.MIN_TEXT:
            print(f"  still blocked: {a['url']}")
            continue
        new_sources.append({"url": a["url"], "raw_content": got[0], "image_urls": [],
                            "title": got[1], "retrieved_via": via, "retrieved_from": a["url"]})
        a["recovered_via"], a["source_url"] = via, a["url"]
        print(f"  read: {a['url']}")
    if not new_sources:
        print("None of the blocked sources could be read this way either.")
        return 0

    sources = (rec.get("sources") or []) + new_sources
    rec["sources"] = sources
    rec["source_types"] = source_types(sources)
    rec["source_hashes"] = {**(rec.get("source_hashes") or {}),
                            **{x["url"]: content_hash(x["raw_content"]) for x in new_sources}}
    m = rec.setdefault("manifest", {})
    changed = 0
    if rec.get("claims") and str(m.get("model", "")).startswith("ollama:"):
        from .evidence.claims import Claim
        weak = [c for c in rec["claims"]
                if c["status"] in ("unsupported", "partial", "not_checked")]
        print(f"Re-checking {len(weak)} weak claims against {len(sources)} sources…")
        judge = checker.Judge(m["model"], args.ollama_url, 16384)
        redo = checker.check_claims(
            [Claim(c["cid"], c["text"], c.get("cited") or [], c.get("section", ""))
             for c in weak], sources, judge)
        by_id = {r["cid"]: r for r in redo}
        for i, c in enumerate(rec["claims"]):
            if c["cid"] in by_id and by_id[c["cid"]]["status"] != c["status"]:
                rec["claims"][i] = by_id[c["cid"]]
                changed += 1
        m["claims_summary"] = checker.summary(rec["claims"])
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rec["report"] = rec.get("report", "") + (
        f"\n\n*Update {stamp}: {len(new_sources)} sources that had blocked Tor were read "
        f"directly (not through Tor) and claims were re-checked; {changed} changed status.*\n")
    rec.setdefault("trail", []).append({"t": 0, "kind": "retry_blocked", "read": len(new_sources),
                                        "changed": changed, "at": stamp})
    m.setdefault("warnings", []).append(
        f"{len(new_sources)} sources were fetched without Tor on {stamp}.")
    vault.update(args.id, rec)
    print(f"Done: {len(new_sources)} sources added, {changed} claims changed status.")
    return 0


def cmd_delete(args, argv) -> int:
    open_vault(args.vault, create_ok=False).delete(args.id)
    print(f"Deleted run {args.id}.")
    return 0


def cmd_wipe(args, argv) -> int:
    v = Vault(args.vault)
    if not v.exists():
        print("No vault to wipe.")
        return 0
    if not os.environ.get(ENV_PASSPHRASE):
        answer = input(f"Permanently destroy the vault at {args.vault} and every saved run? "
                       "This can't be undone. Type WIPE to confirm: ")
        if answer.strip() != "WIPE":
            print("Cancelled.")
            return 1
    n = v.wipe()
    print(f"Vault destroyed ({n} runs).")
    return 0


def cmd_gui(args, argv) -> int:
    from .gui import run
    return run(args.vault)


def searxng_error():
    from .searxng import SearxError
    return SearxError


def cmd_clarify(args, argv) -> int:
    from . import clarify
    from .evidence.checker import Judge
    if not args.model.startswith("ollama:"):
        raise PrivacyError("The clarify step runs on a local Ollama model only.")
    if not privacy._is_local_url(args.ollama_url):
        raise PrivacyError("The clarify step only talks to a local Ollama.")
    try:
        local, cloud = privacy.ollama_models(args.ollama_url)
    except OSError as exc:
        raise PrivacyError(f"Ollama isn't running at {args.ollama_url} ({exc}).") from exc
    privacy.require_local_model(args.model, local, cloud)
    s = clarify.suggest(args.question, Judge(args.model, args.ollama_url, 8192))
    print(json.dumps(s, indent=1) if args.json else clarify.as_text(s))
    return 0


COMMANDS = {
    "gui": cmd_gui, "clarify": cmd_clarify,
    "research": cmd_research, "selftest": cmd_selftest, "list": cmd_list,
    "show": cmd_show, "export": cmd_export, "delete": cmd_delete, "wipe": cmd_wipe,
    "retry-blocked": cmd_retry_blocked,
}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parse_args(argv)
    from .paths import amnesic_warning
    if (warn := amnesic_warning()) and not sandbox.in_sandbox():
        print(f"WARNING: {warn}", file=sys.stderr)
    if OLD_PLAINTEXT_RUNS.exists() and not sandbox.in_sandbox():
        print(f"Note: {OLD_PLAINTEXT_RUNS} holds unencrypted runs from Phase 0. "
              "Delete it when you no longer need them.", file=sys.stderr)
    try:
        return COMMANDS[args.command](args, argv)
    except (PrivacyError, VaultError, sandbox.SandboxError, NothingFoundError,
            searxng_error()) as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 2
