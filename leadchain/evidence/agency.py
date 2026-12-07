"""Agency records: district attorney, sheriff, police, state bureau, FBI, DOJ and corrections newsrooms and
"released documents" pages (agency_sources.csv, operator-editable).

Pages are found in the Internet Archive's index of each official domain (addresses that carry the subject's name
or case number), then read through the shared Fetcher (live, or the archived copy when the page is gone). Each page
is catalogued as a press item; its attached PDFs, videos and audio are catalogued one by one (a bulk case-file
release gives one item per file). Federal agency material is a US government work; state and local releases are
agency records whose reuse terms are not established (links only until checked).
"""
from __future__ import annotations

import csv
import re
import urllib.parse
from pathlib import Path

import identity
from ingest import fetch_with_archive
from intl import fold
from sources import name_slugs

from .base import Adapter, SourceUnavailable, kind_from_text
from .model import Item

SEEDS = Path(__file__).with_name("agency_sources.csv")
MEDIA_EXT = {"pdf": "pdf", "mp4": "video", "mov": "video", "m4v": "video", "webm": "video", "mp3": "audio",
             "wav": "audio", "m4a": "audio", "zip": "archive", "doc": "doc", "docx": "doc"}
VIDEO_HOSTS = ("youtube.com/watch", "youtu.be/", "vimeo.com/", "youtube.com/embed/")


def seeds(state: str | None, county: str | None, towns: list[str] | tuple = ()) -> list[dict]:
    """Agencies for a state (any US state: a row per agency in agency_sources.csv). A county row applies when the
    subject's county is known to be that county (court, jurisdiction) or the subject's town is one of its towns."""
    with SEEDS.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    towns = {fold(t) for t in towns or ()}
    counties = {fold(c) for c in ([county] if isinstance(county, str) else (county or [])) if c}
    out = []
    for r in rows:
        if r["state"] and r["state"] != state:
            continue
        if r["state"] and r["county"]:
            row_towns = {fold(t) for t in (r.get("towns") or "").split(";") if t.strip()}
            if fold(r["county"]) not in counties and not (row_towns & towns):
                continue
        out.append(r)
    return out


def subject_counties(case) -> list[str]:
    """The subject's counties from the case (court or jurisdiction: 'Weld County District Court' -> 'weld'), any
    state; Colorado towns also map through courtdocs."""
    ids = identity.subject_identifiers(case)
    out = []
    for j in ids.get("jurisdiction", []):
        m = re.search(r"\b([a-z][a-z .'-]+?) county\b", fold(j))
        if m:
            out.append(m.group(1).strip())
    if ids.get("state") == "CO":
        import courtdocs
        c = courtdocs.colorado_county(case)
        if c:
            out.append(c)
    return list(dict.fromkeys(out))


def attachments(links, base: str) -> list[tuple[str, str, str]]:
    """(url, label, file type) for files and video links on a page."""
    out, seen = [], set()
    for href, label in links:
        u = urllib.parse.urljoin(base, href)
        path = urllib.parse.urlparse(u).path.lower()
        ext = path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
        ft = MEDIA_EXT.get(ext) or ("video" if any(h in u for h in VIDEO_HOSTS) else "")
        if ft and u not in seen:
            seen.add(u)
            out.append((u, (label or "").strip() or urllib.parse.unquote(path.rsplit("/", 1)[-1]), ft))
    return out


def case_window(case) -> tuple[str, str] | None:
    """(from, to) as YYYYMMDD: the first and last dated fact events of the case (record:event leads), the end + 60
    days. None when the case has no dated events yet."""
    from datetime import date, timedelta
    days = []
    for l in case.leads.values():
        if l.found_by != "record:event" or l.status in ("not-subject", "dead") or "certainty=fact" not in (l.notes or ""):
            continue
        m = re.search(r"\bwhen=(\d{4}-\d{2}-\d{2})(?! \(year only\))", l.notes or "")
        if m:
            try:
                days.append(date.fromisoformat(m.group(1)))
            except ValueError:
                pass
    if not days:
        return None
    return min(days).strftime("%Y%m%d"), (max(days) + timedelta(days=60)).strftime("%Y%m%d")


class Agency(Adapter):
    name = "agency"

    def search(self):
        import courtdocs
        ids = identity.subject_identifiers(self.case)
        rows = seeds(ids.get("state"), subject_counties(self.case), ids.get("loc") or [])
        if ids.get("custody_state") and ids["custody_state"] != ids.get("state"):
            rows += [r for r in seeds(ids["custody_state"], None) if r["state"]]
        slugs = name_slugs(self.case.subject_names())
        cases = [c for c in ids.get("case_numbers", [])][:2]
        rx = "|".join(re.escape(x) for x in slugs + [s.replace("-", "_") for s in slugs] + cases
                      + [c.lower() for c in cases] + [self.case.subject["name"].split()[-1]])
        pages = []
        unavailable = []
        for r in rows:
            if self.used >= self.budget:
                break
            try:
                data = self.get("https://web.archive.org/cdx/search/cdx",
                                params={"url": r["domain"], "matchType": "domain", "output": "json",
                                        "fl": "timestamp,original,mimetype,statuscode",
                                        "filter": [f"original:(?i).*({rx}).*", "statuscode:200"],
                                        "collapse": "urlkey", "limit": "25"},
                                purpose=f"agency pages on {r['domain']}", as_json=True)
            except Exception as e:  # one domain failing is reported, the others still run
                unavailable.append(f"{r['agency']} ({r['domain']}): {type(e).__name__}")
                continue
            for row in (data or [])[1:]:
                d = dict(zip(data[0], row))
                orig = re.sub(r":80/", "/", d["original"]).replace("http://", "https://", 1)
                pages.append((r, orig, d))
        # retest 5, G1: release pages whose address does not carry the name (".../news/2018/discovery-release") are
        # found in the agency's newsroom over the case's own dates (first to last dated record event, + 60 days)
        window = case_window(self.case)
        if window:
            known = {u for _, u, _ in pages}
            for r in rows:
                if self.used >= self.budget or r["kind"] not in ("da", "police", "sheriff", "state-bureau"):
                    continue
                prefix = re.sub(r"^https?://(www\.)?", "", r.get("newsroom") or r["domain"])
                try:
                    data = self.get("https://web.archive.org/cdx/search/cdx",
                                    params={"url": prefix, "matchType": "prefix", "output": "json",
                                            "fl": "timestamp,original,mimetype,statuscode", "from": window[0],
                                            "to": window[1], "filter": [
                                                "original:(?i).*(news|release|press|media|district.?attorney|"
                                                "discovery|case|update).*", "statuscode:200", "mimetype:text/html"],
                                            "collapse": "urlkey", "limit": "30"},
                                    purpose=f"agency newsroom {r['domain']} {window[0]}-{window[1]}", as_json=True)
                except Exception as e:
                    unavailable.append(f"{r['agency']} newsroom: {type(e).__name__}")
                    continue
                for row in (data or [])[1:]:
                    d = dict(zip(data[0], row))
                    orig = re.sub(r":80/", "/", d["original"]).replace("http://", "https://", 1)
                    if orig not in known:
                        known.add(orig)
                        pages.append((r, orig, d))
        if unavailable and not pages:
            raise SourceUnavailable("Internet Archive index unavailable for the agency domains: "
                                    + "; ".join(unavailable[:4]) + (" …" if len(unavailable) > 4 else ""))
        if unavailable:
            self.result.reason = "index unavailable for: " + "; ".join(unavailable)
        files = [(r, u, d) for r, u, d in pages if MEDIA_EXT.get(u.lower().rsplit(".", 1)[-1])]
        html = [(r, u, d) for r, u, d in pages if (r, u, d) not in files]
        for r, u, d in files:  # a released file listed directly in the index
            self.file_item(r, u, urllib.parse.unquote(u.rsplit("/", 1)[-1]), d.get("timestamp", "")[:8], "")
        for r, u, d in html[:max(0, self.budget - self.used)]:
            self.page(r, u)
        if not pages and not unavailable:
            self.result.reason = "no agency page names the subject in the indexed official domains"

    def _lic(self, r: dict) -> tuple[str, str]:
        if r["licence"] == "us-gov-work":
            return "us-gov-work", f"{r['agency']}: US federal government work"
        return "unknown", f"{r['agency']}: agency release; reuse terms not established (check the licence)"

    def file_item(self, r: dict, url: str, label: str, date: str, page_text: str, page_url: str = "", parent=None):
        ft = MEDIA_EXT.get(url.lower().rsplit(".", 1)[-1], "")
        is_video = ft == "video" or any(h in url for h in VIDEO_HOSTS)
        kind = kind_from_text(f"{label} {url}", "press" if ft != "pdf" else "filing", document=ft in ("pdf", "doc"))
        lic, why = self._lic(r)
        status = "agency-released"
        if any(h in url for h in VIDEO_HOSTS):
            lic, why, status = "unknown", f"{r['agency']}: video on a platform; agency upload, check licence", \
                "agency-released"
        item = Item(kind, label, url, r["agency"], "agency", agency_or_court=r["agency"],
                    date_published=(f"{date[:4]}-{date[4:6]}-{date[6:8]}" if len(date) == 8 else date),
                    file_type=ft or ("video" if is_video else ""), public_record_status=status, licence=lic,
                    use_notes=why, found_by="evidence:agency", notes=f"listed on {page_url}" if page_url else "",
                    context=label)  # the page text goes to the identity check only (below)
        self.add(item, page_text[:6000], parent=parent)

    def page(self, r: dict, url: str):
        resp, how = fetch_with_archive(self.f, url, purpose=f"evidence:agency {r['agency']}")
        self.used += 1
        if resp is None:
            return
        text = resp.text or ""
        if not identity.name_spans(text, self.case.subject_names())[0] and \
                not identity.case_number_in(identity.subject_identifiers(self.case), text):
            return  # the page does not name the subject or the case
        when = identity.source_date(text, url)
        lic, why = self._lic(r)
        kind = kind_from_text(resp.title or "", "press")
        kind = kind if kind in ("press", "mugshot", "statement", "affidavit", "autopsy") else "press"
        if kind == "mugshot":
            from .mugshot import STATUTE_RE
            basis = STATUTE_RE.search(text)
            why += "; official booking page; legal basis " + (f"stated: {basis.group(1)}" if basis else "not stated")
        page_item = self.add(Item(kind, resp.title or url, url, r["agency"], "agency", agency_or_court=r["agency"],
                                  date_published=when.isoformat() if when else "", file_type="html",
                                  public_record_status="agency-released", licence=lic,
                                  use_notes=why + ("; read from the Internet Archive copy" if how == "wayback" else ""),
                                  found_by="evidence:agency", context=text[:4000]), text[:8000])
        for u, label, ft in attachments(resp.links, resp.url):
            self.file_item(r, u, label, when.strftime("%Y%m%d") if when else "", text, url, parent=page_item)
