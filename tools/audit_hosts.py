#!/usr/bin/env python3
"""List every outside host named in the code and fail on new ones.

    python3 tools/audit_hosts.py            # check against tools/known_hosts.txt
    python3 tools/audit_hosts.py --update   # accept the current list (review the diff!)

Also fails if a known telemetry/analytics library shows up. Run it after every
upstream merge. Exit code 1 means something new needs a human review.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN = [ROOT / "engine", ROOT / "quietsource"]
KNOWN = ROOT / "tools" / "known_hosts.txt"

URL_RE = re.compile(r"https?://([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")
IGNORE = {"localhost", "example.com", "host"}
TELEMETRY_RE = re.compile(
    r"\b(posthog|sentry_sdk|mixpanel|amplitude|segment\.analytics|plausible|"
    r"googletagmanager|google-analytics|gtag\(|hotjar|datadog|opentelemetry)\b",
    re.IGNORECASE,
)


def scan() -> tuple[dict[str, set[str]], list[str]]:
    hosts: dict[str, set[str]] = {}
    telemetry: list[str] = []
    for base in SCAN:
        for path in base.rglob("*.py"):
            rel = str(path.relative_to(ROOT))
            for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
                for host in URL_RE.findall(line):
                    host = host.lower().rstrip(".")
                    if host not in IGNORE and not host.endswith(".example.com"):
                        hosts.setdefault(host, set()).add(rel)
                if TELEMETRY_RE.search(line) and path.name != "audit_hosts.py":
                    telemetry.append(f"{rel}:{n}: {line.strip()[:100]}")
    return hosts, telemetry


def main() -> int:
    hosts, telemetry = scan()
    if "--update" in sys.argv:
        KNOWN.write_text(
            "# Outside hosts named in the code, reviewed. One per line.\n"
            + "".join(f"{h}\n" for h in sorted(hosts))
        )
        print(f"Wrote {len(hosts)} hosts to {KNOWN.relative_to(ROOT)}")
        return 0

    known = set()
    if KNOWN.exists():
        known = {l.strip() for l in KNOWN.read_text().splitlines()
                 if l.strip() and not l.startswith("#")}
    new = sorted(set(hosts) - known)
    status = 0
    if new:
        status = 1
        print("NEW outside hosts (review before accepting):")
        for h in new:
            print(f"  {h}  <- {', '.join(sorted(hosts[h]))}")
    if telemetry:
        status = 1
        print("Possible telemetry/analytics code:")
        for t in telemetry:
            print(f"  {t}")
    if status == 0:
        print(f"OK: {len(hosts)} known hosts, no new hosts, no telemetry libraries.")
    return status


if __name__ == "__main__":
    sys.exit(main())
