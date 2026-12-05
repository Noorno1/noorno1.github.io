"""Module 3 — news archives and public-domain / openly licensed media.

GDELT (recent coverage), Chronicling America (historic US newspapers,
public domain), Internet Archive (items with their stated licence) and
Wikimedia Commons (licence + author from extmetadata). Every media lead
records its licence; items without a clear licence are marked
"licence unknown — do not publish".
"""
from __future__ import annotations

import re

from net import FetchRefused, Fetcher
from sources import gdelt_articles


def _get(f, url, **kw):
    try:
        r = f.get(url, **kw)
        return r if r.status < 400 else None
    except FetchRefused:
        return None
    except OSError as e:
        f.log("NOTE", url, "SKIP", 0, "", str(e))
        return None


def commons(case, f: Fetcher, query: str, parent_id: str, limit: int = 10) -> list:
    r = _get(f, "https://commons.wikimedia.org/w/api.php",
             params={"action": "query", "generator": "search", "gsrsearch": query, "gsrnamespace": "6",
                     "gsrlimit": str(limit), "prop": "imageinfo", "iiprop": "url|extmetadata",
                     "format": "json"}, purpose="commons")
    leads = []
    if not r:
        return leads
    for page in (r.json().get("query", {}).get("pages", {}) or {}).values():
        ii = (page.get("imageinfo") or [{}])[0]
        md = ii.get("extmetadata", {})
        lic = md.get("LicenseShortName", {}).get("value", "unknown")
        artist = re.sub(r"<[^>]+>", "", md.get("Artist", {}).get("value", "unknown"))[:80]
        url = ii.get("descriptionurl") or ii.get("url", "")
        lead = case.add_lead("media", f"Wikimedia Commons: {page.get('title')} — licence {lic}, author {artist}",
                             [parent_id], source_url=url, found_by="commons", confidence=0.4,
                             notes=f"license={lic}; author={artist}; file={ii.get('url', '')}")
        case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=f"{page.get('title')} {lic}")
        leads.append(lead)
    return leads


def internet_archive(case, f: Fetcher, query: str, parent_id: str, limit: int = 10) -> list:
    r = _get(f, "https://archive.org/advancedsearch.php",
             params={"q": query, "fl[]": ["identifier", "title", "licenseurl", "mediatype", "date"],
                     "rows": str(limit), "output": "json"}, purpose="internet archive")
    leads = []
    if not r:
        return leads
    for d in r.json().get("response", {}).get("docs", []):
        lic = d.get("licenseurl") or "licence unknown — do not publish without permission"
        url = f"https://archive.org/details/{d['identifier']}"
        lead = case.add_lead("media", f"Internet Archive {d.get('mediatype')}: {d.get('title')} ({str(d.get('date', ''))[:10]})",
                             [parent_id], source_url=url, found_by="internet-archive", confidence=0.3,
                             notes=f"license={lic}")
        case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=str(d.get("title")))
        leads.append(lead)
    return leads


def chronicling_america(case, f: Fetcher, query: str, parent_id: str, limit: int = 5) -> list:
    r = _get(f, "https://chroniclingamerica.loc.gov/search/pages/results/",
             params={"andtext": query, "format": "json", "rows": str(limit)}, purpose="chronicling america")
    leads = []
    if not r:
        return leads
    for it in r.json().get("items", []):
        url = "https://chroniclingamerica.loc.gov" + it.get("id", "")
        lead = case.add_lead("media", f"Chronicling America: {it.get('title')} {it.get('date')}", [parent_id],
                             source_url=url, found_by="chronicling-america", confidence=0.3,
                             notes="license=public domain (pre-1964 US newspaper scan, Library of Congress)")
        leads.append(lead)
    return leads


def news(case, f: Fetcher, query: str, parent_id: str) -> list:
    return [case.add_lead("mention", f"[{a['date'][:8]}] {a['title']} ({a['domain']})", [parent_id],
                          source_url=a["url"], found_by="gdelt", confidence=0.4)
            for a in gdelt_articles(f, query, limit=25)]


def run(case, f: Fetcher, llm, query: str | None = None, parent_id: str | None = None,
        historic: bool = False) -> dict:
    query = query or case.subject["name"]
    if case.profile == "sales-prospect":
        query = (case.meta.get("business") or {}).get("name") or query
    parent_id = parent_id or min(case.leads)
    stats = {"commons": len(commons(case, f, query, parent_id)),
             "internet_archive": len(internet_archive(case, f, f'"{query}"', parent_id)),
             "news": len(news(case, f, f'"{query}"', parent_id))}
    if historic:
        stats["chronicling_america"] = len(chronicling_america(case, f, query, parent_id))
    return stats
