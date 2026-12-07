"""Shared public sources: DuckDuckGo HTML, GDELT, Google News RSS, Wikipedia, Wikidata, Wayback Machine.

DuckDuckGo often answers bots with HTTP 202 and a challenge page; the fetcher
detects it, backs off, then marks the host unavailable. news_fallback() then
covers the same ground from GDELT (with a date window), Google News RSS and the
Wayback Machine's index of known news sites.

Wikipedia's robots.txt disallows /w/api.php, so articles are found by title
(/wiki/<Title>, which is allowed): the subject's names and the case name,
following disambiguation pages.

Each function returns plain data; it never writes leads itself. All requests
go through net.Fetcher (guardrails, robots.txt, rate limit, request log).
"""
from __future__ import annotations

import json
import re
import urllib.parse

from net import FetchRefused, Fetcher


def _soft(fn):
    """Source failures (robots refusal, network) are logged by the fetcher and
    skipped; guardrail errors still propagate."""
    def wrap(*a, **kw):
        try:
            return fn(*a, **kw)
        except FetchRefused:
            return []
        except (OSError, ValueError, json.JSONDecodeError) as e:
            f = a[0] if a and isinstance(a[0], Fetcher) else None
            if f:
                f.log("NOTE", fn.__name__, "SKIP", 0, "", f"{type(e).__name__}: {e}")
            return []
    wrap.__name__ = fn.__name__
    return wrap


@_soft
def ddg_search(f: Fetcher, query: str, limit: int = 15, region: str = "wt-wt") -> list[dict]:
    r = f.get("https://html.duckduckgo.com/html/", params={"q": query, "kl": region}, purpose=f"ddg:{query}")
    if r.status >= 400:
        return []
    out = []
    for href, label in r.links:
        u = urllib.parse.urlparse(href)
        if "duckduckgo.com" in (u.hostname or "") and u.path.startswith("/l/"):
            q = urllib.parse.parse_qs(u.query).get("uddg")
            if q:
                href = q[0]
            else:
                continue
        elif "duckduckgo.com" in (u.hostname or ""):
            continue
        if not href.startswith("http") or not label or any(o["url"] == href for o in out):
            continue
        out.append({"url": href, "title": label})
        if len(out) >= limit:
            break
    return out


DDG_HOST = "html.duckduckgo.com"


def ddg_available(f: Fetcher) -> bool:
    return not f.cooling(DDG_HOST) and DDG_HOST not in getattr(f, "unavailable", {})


@_soft
def gdelt_articles(f: Fetcher, query: str, limit: int = 50, timespan: str = "", start: str = "",
                   end: str = "") -> list[dict]:
    """GDELT DOC 2.0. With no timespan GDELT searches only the last 3 months: pass timespan (e.g. "12m")
    or start/end ("YYYYMMDD"; GDELT's archive starts in 2017) for older coverage."""
    params = {"query": query, "mode": "ArtList", "format": "json", "maxrecords": str(limit),
              "sort": "DateDesc"}
    if timespan:
        params["timespan"] = timespan
    elif start:
        params["startdatetime"] = start.ljust(14, "0")
        params["enddatetime"] = (end or __import__("identity").today().strftime("%Y%m%d")).ljust(14, "0")
    r = f.get("https://api.gdeltproject.org/api/v2/doc/doc", params=params, purpose="gdelt")
    if r.status >= 400 or not r.body.strip().startswith(b"{"):
        return []
    return [{"url": a.get("url"), "title": a.get("title", ""), "date": a.get("seendate", ""),
             "domain": a.get("domain", ""), "language": a.get("language", "")}
            for a in r.json().get("articles", [])]


@_soft
def google_news_rss(f: Fetcher, query: str, cc: str = "US", lang: str = "en", limit: int = 30) -> list[dict]:
    """Google News RSS search (public feed). Items: url (may be a news.google.com redirect), title, source, date."""
    import xml.etree.ElementTree as ET
    r = f.get("https://news.google.com/rss/search",
              params={"q": query, "hl": f"{lang}-{cc}", "gl": cc, "ceid": f"{cc}:{lang}"}, purpose="google news rss")
    if r.status >= 400 or b"<rss" not in r.body[:500]:
        return []
    out = []
    for it in ET.fromstring(r.body).iter("item"):
        src = it.find("source")
        out.append({"url": it.findtext("link") or "", "title": it.findtext("title") or "",
                    "date": it.findtext("pubDate") or "", "source": (src.text if src is not None else "") or "",
                    "source_url": src.get("url", "") if src is not None else ""})
        if len(out) >= limit:
            break
    return out


# national outlets, plus a few regional ones per US state, searched in the Wayback Machine's index
NEWS_DOMAINS = ["apnews.com", "cnn.com", "nytimes.com", "nbcnews.com", "cbsnews.com", "abcnews.go.com",
                "washingtonpost.com", "usatoday.com", "reuters.com", "foxnews.com", "people.com"]
STATE_NEWS = {
    "CO": ["denverpost.com", "9news.com", "kdvr.com", "thedenverchannel.com", "denver7.com", "greeleytribune.com", "coloradoan.com",
           "cpr.org", "dailycamera.com"],
    "TX": ["dallasnews.com", "houstonchronicle.com", "statesman.com", "expressnews.com"],
    "CA": ["latimes.com", "sfchronicle.com", "sacbee.com", "mercurynews.com"],
    "FL": ["tampabay.com", "miamiherald.com", "orlandosentinel.com", "sun-sentinel.com"],
    "NY": ["nydailynews.com", "nypost.com", "newsday.com", "syracuse.com"],
    "WI": ["jsonline.com", "madison.com"], "IL": ["chicagotribune.com", "suntimes.com"],
    "AZ": ["azcentral.com", "tucson.com"], "PA": ["inquirer.com", "post-gazette.com", "pennlive.com"],
    "OH": ["dispatch.com", "cleveland.com", "cincinnati.com"], "GA": ["ajc.com"], "WA": ["seattletimes.com"],
    "NC": ["newsobserver.com", "charlotteobserver.com"], "MI": ["freep.com", "detroitnews.com", "mlive.com"],
}


@_soft
def wayback_news(f: Fetcher, slugs: list[str], domains: list[str], per_domain: int = 15) -> list[dict]:
    """Archived article URLs on known news sites whose address contains the subject's name slug
    (e.g. denverpost.com/2018/11/19/chris-watts-sentenced/). Wayback CDX index, one query per domain."""
    out, seen = [], set()
    rx = "|".join(re.escape(s) for s in slugs if s)
    if not rx:
        return []
    # case-outcome articles first (a busy story has hundreds of URLs: the sentencing piece can be past the limit)
    passes = [f"original:.*({rx}).*(sentenc|plead|pleads|guilty|convict|verdict).*", f"original:.*({rx}).*"]
    jobs = [(dom, flt) for flt in passes for dom in domains]  # outcome pass over every site first (CDX is capped)
    for dom, flt in jobs:
        if f.cooling("web.archive.org"):
            break
        try:
            r = f.get("https://web.archive.org/cdx/search/cdx",
                      params={"url": dom, "matchType": "domain", "output": "json", "fl": "timestamp,original,statuscode",
                              "filter": [flt, "statuscode:200"], "collapse": "urlkey",
                              "limit": str(per_domain)}, store=False, purpose=f"wayback cdx news {dom}")
        except FetchRefused:  # CDX cap reached or timed out: keep what was found so far
            break
        except OSError:
            continue
        if r.status >= 400 or not r.body.strip().startswith(b"["):
            continue
        rows = r.json()
        if not rows:
            continue
        for row in rows[1:]:
            d = dict(zip(rows[0], row))
            u = re.sub(r":80/", "/", d["original"]).replace("http://", "https://", 1)
            key = u.split("?")[0].rstrip("/")
            if key in seen or re.search(r"(?i)\.(jpg|png|gif|css|js)$|/(tag|author|feed|amp)/", key):
                continue
            seen.add(key)
            out.append({"url": u, "title": key.rsplit("/", 1)[-1].replace("-", " ") or u, "date": d["timestamp"][:8],
                        "archived": f"https://web.archive.org/web/{d['timestamp']}/{d['original']}"})
    return out


def name_slugs(names: list[str]) -> list[str]:
    """URL slugs news sites use for a person: 'chris-watts', 'christopher-watts', 'christopher-lee-watts'."""
    from intl import fold
    out = []
    for n in names:
        parts = [p for p in re.split(r"[^a-z0-9]+", fold(n)) if p]
        if len(parts) >= 2:
            for slug in ("-".join(parts), f"{parts[0]}-{parts[-1]}"):
                if slug not in out:
                    out.append(slug)
    return out


def news_fallback(f: Fetcher, names: list[str], location: str = "", state: str | None = None,
                  cc: str = "US", gdelt_start: str = "20170101", limit: int = 60) -> list[dict]:
    """When web search is unavailable: GDELT (with a date window and backoff), Google News RSS for
    name + location, and Wayback CDX over national and in-state news sites. Hits: url, title, via, date."""
    hits, seen = [], set()

    def add(h, via):
        u = h.get("url") or ""
        if u and u not in seen:
            seen.add(u)
            hits.append({"url": u, "title": h.get("title") or u, "via": via, "date": h.get("date", ""),
                         **({"archived": h["archived"]} if h.get("archived") else {}),
                         **({"source": h["source"]} if h.get("source") else {})})
    name = names[0]
    for q in dict.fromkeys(f'"{n}"' for n in names[:3]):
        for a in gdelt_articles(f, q, limit=50, start=gdelt_start):
            add(a, "gdelt")
    loc = (location or "").split(",")[0].strip()
    for q in dict.fromkeys([f'"{name}" sentenced', f'"{name}" pleaded guilty', f'"{name}" {loc}'.strip(), f'"{name}"']
                           + [f'"{n}" sentenced' for n in names[1:3]] + [f'"{n}"' for n in names[1:3]]):
        for it in google_news_rss(f, q, cc=cc or "US"):
            add(it, "google-news")
    # every national outlet and every in-state outlet (no cap: CNN, NYT, AP and the local paper were missed before)
    domains = list(dict.fromkeys(STATE_NEWS.get(state or "", []) + NEWS_DOMAINS))
    for h in wayback_news(f, name_slugs(names), domains):
        add(h, "wayback")
    return hits[:limit]


@_soft
def wiki_search(f: Fetcher, query: str, limit: int = 5, lang: str = "en") -> list[str]:
    r = f.get(f"https://{lang}.wikipedia.org/w/api.php",
              params={"action": "query", "list": "search", "srsearch": query, "format": "json",
                      "srlimit": str(limit)}, purpose="wikipedia search")
    return [h["title"] for h in r.json().get("query", {}).get("search", [])]


@_soft
def wiki_page(f: Fetcher, title: str, lang: str = "en"):
    url = f"https://{lang}.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
    r = f.get(url, purpose="wikipedia page")
    if r.status >= 400:
        return []
    qid = ""
    links = []
    for href, label in r.links:
        m = re.search(r"wikidata\.org/wiki/(?:Special:EntityPage/)?(Q\d+)", href)
        if m and not qid:
            qid = m.group(1)
        if re.match(rf"https://{lang}\.wikipedia\.org/wiki/[^:#?]+$", href):
            links.append((urllib.parse.unquote(href.rsplit("/wiki/", 1)[1]).replace("_", " "), label))
    disamb = bool(re.search(r"(?i)may (also )?refer to|disambiguation page", r.text[:3000]))
    refs = []
    for href, label in r.links:
        h = (urllib.parse.urlparse(href).hostname or "")
        if href.startswith("http") and not re.search(r"wikipedia\.org|wikimedia\.org|wikidata\.org|"
                                                     r"mediawiki\.org|wikisource|wiktionary|creativecommons|"
                                                     r"foundation\.wiki|wikimediafoundation", h):
            if href not in refs:
                refs.append(href)
    return [{"url": r.url, "title": r.title, "text": r.text, "main": (r.raw or {}).get("main", ""), "raw": r.raw,
             "refs": refs, "qid": qid, "disambiguation": disamb, "links": links}]


def wiki_titles(names: list[str], case_name: str = "") -> list[str]:
    """Article titles to try: each name (Title Case), plus the case name ("Watts family murders")."""
    out = []
    for n in list(names) + ([case_name] if case_name else []):
        n = " ".join(n.split())
        if not n:
            continue
        cands = [n, n[:1].upper() + n[1:], " ".join(w[:1].upper() + w[1:] for w in n.split())]
        for c in cands:
            if c not in out:
                out.append(c)
    return out


def wiki_seed(f: Fetcher, names: list[str], case_name: str = "", lang: str = "en", accept=None,
              max_pages: int = 6) -> list[dict]:
    """Wikipedia articles about the subject, found by title. Disambiguation pages are followed one level,
    keeping entries whose description shares a word with the subject's identifiers. `accept(page)` decides
    whether a page is about the subject (e.g. identity.page_verdict == 'matched')."""
    tried, pages = set(), []
    queue = [(t, 0) for t in wiki_titles(names, case_name)]
    while queue and len(tried) < max_pages * 3:
        title, depth = queue.pop(0)
        if title in tried:
            continue
        tried.add(title)
        for page in wiki_page(f, title, lang=lang):
            if page["disambiguation"] and depth == 0:
                from intl import fold
                lastnames = {fold(n.split()[-1]) for n in names if n.split()}
                for t, label in page["links"]:
                    if any(ln in fold(t) for ln in lastnames) and t not in tried:
                        queue.append((t, 1))
                continue
            if any(p["url"] == page["url"] or p["title"] == page["title"] for p in pages):  # redirects
                continue
            if accept is None or accept(page):
                pages.append(page)
        if len(pages) >= max_pages:
            break
    return pages


@_soft
def wikidata_search(f: Fetcher, name: str) -> list[dict]:
    r = f.get("https://www.wikidata.org/w/api.php",
              params={"action": "wbsearchentities", "search": name, "language": "en",
                      "format": "json", "limit": "5"}, purpose="wikidata")
    return [{"id": e["id"], "label": e.get("label", ""), "description": e.get("description", ""),
             "url": "https://www.wikidata.org/wiki/" + e["id"]} for e in r.json().get("search", [])]


@_soft
def wayback_closest(f: Fetcher, url: str) -> list[dict]:
    r = f.get("https://archive.org/wayback/available", params={"url": url}, store=False,
              purpose="wayback")
    snap = r.json().get("archived_snapshots", {}).get("closest") if r.status < 400 else None
    if snap and snap.get("available"):
        return [{"url": snap["url"].replace("http://", "https://", 1), "timestamp": snap["timestamp"],
                 "status": snap.get("status")}]
    return []


@_soft
def wayback_cdx(f: Fetcher, url: str, limit: int = 10) -> list[dict]:
    r = f.get("https://web.archive.org/cdx/search/cdx",
              params={"url": url, "output": "json", "limit": str(limit), "fl": "timestamp,original,statuscode",
                      "collapse": "digest"}, store=False, purpose="wayback cdx")
    if r.status >= 400 or not r.body.strip().startswith(b"["):
        return []
    rows = r.json()
    return [dict(zip(rows[0], row)) for row in rows[1:]] if rows else []
