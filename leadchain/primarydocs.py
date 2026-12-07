"""U1 (usefulness bench): primary court documents as verification sources (plain code, no LLM).

Every source here publishes the court's own record, or a labelled copy of it:
  * the Colorado Judicial Branch "cases of interest" folders (courtdocs.py; live or the Wayback `id_` copy);
  * per-state court document hosts (court_doc_hosts.csv): a fixed address per case number (the Idaho Supreme
    Court's cases-of-interest summary PDF), a case folder listed from the Internet Archive index, or files on a court
    or county site whose address carries the case number. A host whose robots.txt disallows us (flcourts.gov) is
    read only from its Wayback copy, never live;
  * the U.S. Supreme Court docket page for a docket number a matched source stated;
  * CourtListener (COURTLISTENER_TOKEN in .env): opinions (a "copy of court opinion") and free RECAP documents on
    storage.courtlistener.com. A PACER purchase is never made: PACER hosts are blocked;
  * DocumentCloud public documents (a public-record copy, tier T2: identity still needs two anchors).
Justia and FindLaw opinion pages come in through the record search (tiers.COPY_RULES labels them).

Nothing here decides identity: each document is read by crimerecord.docket_documents and judged by the same
two-anchor rule as any page. Nothing is guessed: a scanned PDF without a text layer is marked needs-OCR.
"""
from __future__ import annotations

import csv
import re
import urllib.parse
from pathlib import Path

import identity
from tiers import copy_label

HOSTS_CSV = Path(__file__).with_name("court_doc_hosts.csv")
SCOTUS_DOCKET = "https://www.supremecourt.gov/docket/docketfiles/html/public/{yy}-{num}.html"
CL_API = "https://www.courtlistener.com/api/rest/v4/search/"
CL_SITE = "https://www.courtlistener.com"
CL_STORAGE = "https://storage.courtlistener.com/"
DC_API = "https://api.www.documentcloud.org/api/documents/search/"


def hosts(state: str) -> list[dict]:
    with HOSTS_CSV.open(encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh) if r["state"] == state]


def number_pattern(key: tuple) -> str:
    """A regex for the ways a court writes one case number in a file name."""
    yy, kind, num = key
    court = identity.case_court(key)
    if court == "county-coded":
        return rf"{kind[:2]}[-_ ]?{kind[2:]}[-_ ]?(?:20)?{yy}[-_ ]?0*{num}"
    if court == "appeal":
        return rf"{kind[0]}D(?:20)?{yy}[-_ ]?0*{num}"
    if court == "federal":
        return rf"{yy}[-_ ]?{kind[3:]}[-_ ]?0*{num}"
    return rf"(?:(?:19|20)?{yy})[-_ ]?{kind}[-_ ]?0*{num}"


def _doc(url: str, title: str, cn: str, court: str, source: str, date: str = "", archived: str = "",
         live: bool = True) -> dict:
    import courtdocs
    name = urllib.parse.unquote(url.rstrip("/").rsplit("/", 1)[-1])
    ftype = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return {"url": url, "archived": archived, "live": live, "title": title, "date": date, "case_number": cn,
            "court": court, "kind": courtdocs.kind_of(title), "file_type": ftype, "source": source,
            "label": copy_label(url)}


def _rows_to_docs(rows, cn, court, source, live, seen) -> list[dict]:
    out = []
    for d in rows or []:
        orig = re.sub(r":80/", "/", d["original"]).replace("http://", "https://", 1)
        if orig in seen or orig.endswith("/"):
            continue
        seen.add(orig)
        name = urllib.parse.unquote(orig.rsplit("/", 1)[-1].split("?")[0])
        title = re.sub(r"\.(pdf|docx?|html?)$", "", name, flags=re.I).replace("-", " ").replace("_", " ").strip()
        out.append(_doc(orig, title or name, cn, court, source, d["timestamp"][:8],
                        f"https://web.archive.org/web/{d['timestamp']}id_/{d['original']}", live))
    return out


def host_documents(case, f, limit: int = 20) -> tuple[list[dict], list[str]]:
    """Documents on the subject state's court hosts (court_doc_hosts.csv) for every known case number."""
    from courtdocs import _cdx_rows
    ids = identity.subject_identifiers(case)
    st = ids.get("state")
    rows = hosts(st) if st else []
    docs, notes, seen = [], [], set()
    for cn in ids.get("case_numbers", []):
        key = identity.case_key(cn)
        court = identity.case_court(key)
        if court in ("", "scotus", "federal"):
            continue
        case_str = cn.replace(identity.SCOTUS_TAG, "").upper()
        for h in rows:
            where = h["where"]
            if "{n}" in where:
                if court != "appeal":
                    continue
                where = where.replace("{n}", key[1][0])
            elif "{case}" in where:
                if court not in ("county-coded", "state"):
                    continue
                where = where.replace("{case}", case_str)
            live = h["live"].strip().lower() == "yes"
            label = f"{h['source']}, case {case_str}"
            if h["mode"] == "direct":
                if where not in seen:
                    seen.add(where)
                    docs.append(_doc(where, f"{h['source']}: case {case_str}", case_str, h["source"], h["source"],
                                     live=live))
                continue
            params = {"url": where, "matchType": "prefix", "output": "json",
                      "fl": "timestamp,original,mimetype,statuscode", "filter": ["statuscode:200"],
                      "collapse": "urlkey", "limit": str(limit)}
            if h["mode"] == "filter":
                params["filter"] = [f"original:(?i).*{number_pattern(key)}.*", "statuscode:200"]
            got = _cdx_rows(f, params, f"court documents {case_str} ({h['source']})")
            if got is None:
                notes.append(f"{label}: Internet Archive index unavailable (source unavailable, rerun later)")
                continue
            docs += _rows_to_docs(got, case_str, h["source"], h["source"], live, seen)
    return docs, notes


def scotus_documents(case) -> list[dict]:
    out = []
    for cn in identity.subject_identifiers(case).get("case_numbers", []):
        key = identity.case_key(cn)
        if identity.case_court(key) == "scotus":
            num = f"{key[0]}-{key[2]}"
            out.append(_doc(SCOTUS_DOCKET.format(yy=key[0], num=key[2]), f"U.S. Supreme Court docket No. {num}",
                            f"{num}{identity.SCOTUS_TAG}", "Supreme Court of the United States",
                            "Supreme Court of the United States (docket)"))
    return out


def _named(text: str, case) -> bool:
    last = case.subject["name"].split()[-1].lower()
    return bool(re.search(r"\b" + re.escape(last) + r"\b", (text or "").lower()))


def courtlistener_documents(case, f, max_docs: int = 6) -> tuple[list[dict], list[str]]:
    """Opinions and free RECAP documents whose case name carries the subject's last name. Token from .env only:
    sent in the Authorization header, never in a URL, log or file."""
    import config
    token = config.secret("COURTLISTENER_TOKEN")
    name = case.subject["name"]
    if not token:
        return [], [f"CourtListener opinions and RECAP: skipped, no COURTLISTENER_TOKEN in .env (search by hand: "
                    f"{CL_SITE}/?q=%22{urllib.parse.quote(name)}%22)"]
    from net import FetchRefused
    hdr = {"Authorization": f"Token {token}"}
    docs, notes = [], []
    for typ in ("o", "r"):
        try:
            r = f.get(CL_API, params={"type": typ, "q": f'"{name}"', "order_by": "dateFiled desc"}, headers=hdr,
                      purpose=f"CourtListener {'opinion' if typ == 'o' else 'RECAP'} search")
            data = r.json() if r.status < 400 else None
        except (FetchRefused, OSError, ValueError):
            data = None
        if data is None:
            notes.append(f"CourtListener {'opinions' if typ == 'o' else 'RECAP'}: unavailable (rerun later)")
            continue
        for d in data.get("results", []):
            cname = d.get("caseName") or ""
            if not _named(cname, case):
                continue
            cn = d.get("docketNumber") or ""
            court = d.get("court") or d.get("court_id") or ""
            if typ == "o" and d.get("absolute_url"):
                docs.append(_doc(CL_SITE + d["absolute_url"], f"{cname} ({court}) opinion", cn, court,
                                 "CourtListener opinion", (d.get("dateFiled") or "")[:10].replace("-", "")))
            for rd in (d.get("recap_documents") or [])[:3] if typ == "r" else []:
                if rd.get("is_available") and rd.get("filepath_local"):  # free copy only, never a PACER purchase
                    docs.append(_doc(CL_STORAGE + rd["filepath_local"].lstrip("/"),
                                     f"{cname}: {rd.get('description') or 'RECAP document'}", cn, court,
                                     "CourtListener RECAP (free copy)", (rd.get("entry_date_filed") or "")[:10].replace("-", "")))
            if len(docs) >= max_docs:
                break
    return docs[:max_docs], notes


def documentcloud_documents(case, f, max_docs: int = 5) -> tuple[list[dict], list[str]]:
    """Public DocumentCloud uploads whose title or description names the subject: their text file is read."""
    from net import FetchRefused
    name = case.subject["name"]
    try:
        r = f.get(DC_API, params={"q": f'"{name}"', "per_page": "10"}, purpose="DocumentCloud public documents")
        data = r.json() if r.status < 400 else None
    except (FetchRefused, OSError, ValueError):
        data = None
    if data is None:
        return [], ["DocumentCloud: unavailable (rerun later)"]
    docs = []
    for d in data.get("results", []):
        if d.get("access", "public") != "public" or not _named(f"{d.get('title', '')} {d.get('description', '')}", case):
            continue
        asset = (d.get("asset_url") or "https://s3.documentcloud.org/").rstrip("/") + "/"
        txt = f"{asset}documents/{d['id']}/{d.get('slug', 'document')}.txt"
        org = d.get("organization")
        who = (org.get("name") if isinstance(org, dict) else "") or d.get("source") or "unknown uploader"
        doc = _doc(txt, f"{d.get('title', 'document')} (DocumentCloud, uploaded by {who})", "", "",
                   "DocumentCloud (public-record copy)", (d.get("created_at") or "")[:10].replace("-", ""))
        doc["canonical"] = d.get("canonical_url", "")
        docs.append(doc)
        if len(docs) >= max_docs:
            break
    return docs, []


def list_documents(case, f) -> tuple[list[dict], list[str]]:
    """All primary documents for the case, most useful kinds first. (documents, notes)"""
    import courtdocs
    docs, notes = courtdocs.list_colorado_documents(case, f)
    for d in docs:
        d.setdefault("live", True)
        d.setdefault("label", "")
    seen = {d["url"] for d in docs}
    more, n = host_documents(case, f)
    notes += n
    more += scotus_documents(case)
    cl, n = courtlistener_documents(case, f)
    notes += n
    dc, n = documentcloud_documents(case, f)
    notes += n
    for d in more + cl + dc:
        if d["url"] not in seen:
            seen.add(d["url"])
            docs.append(d)
    docs.sort(key=lambda d: (courtdocs._rank(d["title"]), d["source"].startswith("DocumentCloud"), d["title"]))
    return docs, notes
