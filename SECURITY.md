# Security policy

Quiet Source is built for people whose safety can depend on their research staying private. Security reports are taken seriously and handled first.

## Reporting a vulnerability

**Please don't open a public issue.** Use GitHub's private reporting instead: on this repository's **Security** tab, choose **Report a vulnerability**. Only the maintainers can see the report.

Please include what you found, how to reproduce it, and what an attacker could do with it. If you'd rather stay anonymous, a GitHub account created for the purpose is fine.

## What to expect

- An acknowledgement within 7 days.
- A fix, or a plan with a timeline, within 30 days for serious issues. We'll keep you updated.
- Credit in the release notes if you want it.
- Please give us a reasonable chance to fix the issue before publishing details. We will not take legal action against good-faith research.

## Scope

In scope: anything that could leak what a user researches or who they are (network traffic outside Tor, DNS leaks, data written to disk unencrypted, the vault, the app window), and the integrity of release bundles.

See [SECURITY-AUDIT.md](SECURITY-AUDIT.md) for the internal audit, known limitations and open items.

## Verifying releases

Release bundles are signed. The public key and its fingerprint are in [`keys/`](keys/) and the README; check the fingerprint against a second place it's published before trusting a bundle.
