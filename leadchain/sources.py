"""Shared public sources: DuckDuckGo HTML, GDELT, Wikipedia, Wikidata, Wayback Machine.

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


@_soft
def gdelt_articles(f: Fetcher, query: str, limit: int = 50, timespan: str = "") -> list[dict]:
    params = {"query": query, "mode": "ArtList", "format": "json", "maxrecords": str(limit),
              "sort": "DateDesc"}
    if timespan:
        params["timespan"] = timespan
    r = f.get("https://api.gdeltproject.org/api/v2/doc/doc", params=params, purpose="gdelt")
    if r.status >= 400 or not r.body.strip().startswith(b"{"):
        return []
    return [{"url": a.get("url"), "title": a.get("title", ""), "date": a.get("seendate", ""),
             "domain": a.get("domain", ""), "language": a.get("language", "")}
            for a in r.json().get("articles", [])]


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
    refs = []
    for href, label in r.links:
        h = (urllib.parse.urlparse(href).hostname or "")
        if href.startswith("http") and not re.search(r"wikipedia\.org|wikimedia\.org|wikidata\.org|"
                                                     r"mediawiki\.org|wikisource|wiktionary|creativecommons|"
                                                     r"foundation\.wiki|wikimediafoundation", h):
            if href not in refs:
                refs.append(href)
    return [{"url": r.url, "title": r.title, "text": r.text, "raw": r.raw, "refs": refs}]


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
