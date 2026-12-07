"""Source type labels. A label describes what kind of source it is; it isn't
a verdict on whether the source is right."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

LABELS = {
    "official": "Official / government",
    "academic": "Academic / research",
    "news": "News media",
    "reference": "Reference (encyclopedia)",
    "ngo": "NGO / advocacy",
    "forum": "Forum / user-generated",
    "commercial": "Company / commercial",
    "web": "Other website",
    "document": "Your document",
}

OFFICIAL = re.compile(r"(\.gov(\.[a-z]{2})?$|\.gouv\.fr$|\.gc\.ca$|\.europa\.eu$|\.int$|"
                      r"\.mil$|\.parliament\.uk$|\.bund\.de$|\.admin\.ch$|\.govt\.nz$|"
                      r"\.gov\.au$|^(who|un|oecd|worldbank|imf|wto)\.)")
ACADEMIC_HOSTS = {
    "ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov", "europepmc.org",
    "ebi.ac.uk", "sciencedirect.com", "springer.com", "link.springer.com", "nature.com",
    "wiley.com", "onlinelibrary.wiley.com", "tandfonline.com", "mdpi.com", "frontiersin.org",
    "plos.org", "journals.plos.org", "arxiv.org", "biorxiv.org", "medrxiv.org", "ssrn.com",
    "jstor.org", "openalex.org", "semanticscholar.org", "pubs.acs.org", "acs.org", "bmj.com",
    "thelancet.com", "nejm.org", "jamanetwork.com", "cell.com", "science.org", "pnas.org",
    "sagepub.com", "journals.sagepub.com", "oup.com", "academic.oup.com", "cambridge.org",
    "researchgate.net", "doi.org", "iopscience.iop.org", "ieee.org", "ieeexplore.ieee.org",
}
NEWS_HOSTS = {
    "bbc.com", "bbc.co.uk", "reuters.com", "apnews.com", "nytimes.com", "theguardian.com",
    "washingtonpost.com", "wsj.com", "ft.com", "economist.com", "npr.org", "cnn.com",
    "aljazeera.com", "bloomberg.com", "politico.com", "axios.com", "theatlantic.com",
    "lemonde.fr", "spiegel.de", "dw.com", "france24.com", "abc.net.au", "cbc.ca", "nbcnews.com",
    "cbsnews.com", "abcnews.go.com", "usatoday.com", "latimes.com", "independent.co.uk",
    "telegraph.co.uk", "propublica.org", "theintercept.com", "vox.com", "time.com",
}
REFERENCE_HOSTS = {"wikipedia.org", "britannica.com", "wikimedia.org"}
FORUM_HOSTS = {"reddit.com", "old.reddit.com", "news.ycombinator.com", "stackexchange.com",
               "stackoverflow.com", "quora.com", "lemmy.world", "discourse.org", "x.com",
               "twitter.com", "facebook.com", "tiktok.com", "youtube.com", "medium.com",
               "substack.com", "tumblr.com"}


def _matches(host: str, hosts: set[str]) -> bool:
    return any(host == h or host.endswith("." + h) for h in hosts)


def label(url: str, retrieved_via: str | None = None) -> str:
    if not url.startswith("http"):
        return "document"
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    if retrieved_via == "Europe PMC":
        return "academic"
    if _matches(host, ACADEMIC_HOSTS) or host.endswith(".ac.uk") or host.endswith(".edu") \
            or re.search(r"(^|\.)(journals?|scholar)\.", host):
        return "academic"
    if OFFICIAL.search(host):
        return "official"
    if _matches(host, NEWS_HOSTS):
        return "news"
    if _matches(host, REFERENCE_HOSTS) or _matches(host, WIKI_MIRRORS):
        return "reference"
    if _matches(host, FORUM_HOSTS) or "forum" in host:
        return "forum"
    if host.endswith(".org"):
        return "ngo"
    if host.endswith(".com") or host.endswith(".co"):
        return "commercial"
    return "web"


def site_name(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return host or "Local document"


# ------------------------------------------------------------------ flags
# Signs that a source has a commercial interest in what it says. A flag is a
# reason to look for a second source, not proof the page is wrong.
FLAG_LABELS = {
    "sells": "Sells related products",
    "affiliate": "Affiliate links",
    "sponsored": "Sponsored / paid content",
    "press_release": "Press release",
}
PRESS_HOSTS = {"prnewswire.com", "businesswire.com", "globenewswire.com", "accesswire.com",
               "einpresswire.com", "newswire.com", "prweb.com", "prlog.org", "openpr.com",
               "presspage.com", "mynewsdesk.com"}
SHOP = re.compile(r"\b(add to (cart|basket|bag)|buy now|shop now|free shipping|checkout|"
                  r"in stock|out of stock|order now|subscribe and save|use (promo )?code|"
                  r"shop (the|our)|view cart|\d{1,2}% off)\b", re.IGNORECASE)
PRICE = re.compile(r"(?:[$€£]\s?\d{1,4}(?:[.,]\d{2})?|\d{1,4}[.,]\d{2}\s?(?:USD|EUR|GBP|€))")
AFFILIATE = re.compile(r"\b(affiliate (links?|commission|disclosure)|(may|might) earn (a|an) "
                       r"(small )?(commission|fee)|earn (a )?commission|amazon associate|"
                       r"commission (at no|from qualifying)|paid (a )?commission)\b",
                       re.IGNORECASE)
SPONSORED = re.compile(r"\b(sponsored (content|post|article|by)|paid (partnership|post|content)|"
                       r"advertorial|this (post|article|content) (is|was) sponsored|"
                       r"partner content|in partnership with|paid for by)\b", re.IGNORECASE)
PRESS = re.compile(r"\b(for immediate release|media contacts?:|press contacts?:|"
                   r"/prnewswire/|/globe newswire/|\(business wire\))", re.IGNORECASE)


def flags(url: str, text: str) -> list[str]:
    """Commercial-interest flags for one source, from its address and text."""
    if not url.startswith("http"):
        return []
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    out = []
    shop_hits = {m.group(0).lower() for m in SHOP.finditer(text or "")}
    if len(shop_hits) >= 2 or (shop_hits and len(PRICE.findall(text or "")) >= 3):
        out.append("sells")
    if AFFILIATE.search(text or ""):
        out.append("affiliate")
    if SPONSORED.search(text or ""):
        out.append("sponsored")
    if _matches(host, PRESS_HOSTS) or PRESS.search(text or ""):
        out.append("press_release")
    return out


# How much a source counts when ranking evidence. Not a truth score: a forum
# post can be right and a ministry wrong, but a claim resting on the weaker
# kinds needs more checking.
TYPE_WEIGHT = {"official": 1.0, "academic": 1.0, "document": 1.0, "news": 0.9,
               "reference": 0.8, "ngo": 0.7, "web": 0.6, "commercial": 0.5, "forum": 0.3}
STRONG_TYPES = {"official", "academic", "news"}


def weight(source_type: str, source_flags: list[str] | None = None) -> float:
    w = TYPE_WEIGHT.get(source_type, 0.6)
    return w * (0.5 if source_flags else 1.0)


# Hosts that publish many independent authors' work: each article is its own
# source there, not the host.
ARTICLE_HOSTS = ACADEMIC_HOSTS | {"cdn.who.int", "iris.who.int", "pdfs.semanticscholar.org",
                                  "zenodo.org", "osf.io", "hal.science", "scielo.org"}


# Sites that republish Wikipedia articles: the same source, not a second one.
WIKI_MIRRORS = {"wikipedia.org", "handwiki.org", "mdwiki.org", "wikiwand.com", "wikizero.com",
                "dbpedia.org", "everybodywiki.com", "alchetron.com", "infogalactic.com",
                "wiki2.org", "en-academic.com", "wikimili.com", "encyclopedia.pub"}


def site_key(url: str) -> str:
    """The organisation behind an address, roughly: its registrable domain.
    On article hosts (PubMed Central, arXiv, publishers) it's the article."""
    p = urlsplit(url)
    host = (p.hostname or "").lower().removeprefix("www.")
    if _matches(host, WIKI_MIRRORS):
        return "wikipedia.org"
    if _matches(host, ARTICLE_HOSTS) and p.path.strip("/"):
        return host + "/" + p.path.strip("/").lower()
    parts = host.split(".")
    if len(parts) >= 3 and (parts[-2] in {"co", "com", "org", "gov", "ac", "net", "edu"}
                            and len(parts[-1]) == 2):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host or url
