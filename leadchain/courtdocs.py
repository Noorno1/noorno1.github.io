"""Public court-case documents on official court sites (plain code, no LLM).

Colorado Judicial Branch: for "cases of interest" the court posted its public filings (complaint and information,
arrest-warrant affidavit, plea agreement, sentencing orders, register of actions) as PDFs in a per-case folder,
e.g. courts.state.co.us/userfiles/file/Court_Probation/19th_Judicial_District/caseofinterest/2018CR2003/ (Weld
County is the 19th Judicial District). The old site is gone; the folder is listed from the Internet Archive's
index (Wayback CDX, prefix search) and the newer coloradojudicial.gov file area is searched the same way.

Only documents the court itself published are listed. Nothing behind a login or a fee is touched. A case search by
name and year has no free statewide portal in Colorado: that stays a "check by hand" link (discover.court_docket).
"""
from __future__ import annotations

import re
import urllib.parse

import identity
from intl import fold

# Colorado county -> judicial district (as numbered when the case-of-interest folders were in use)
CO_COUNTY_DISTRICT = {
    "jefferson": 1, "gilpin": 1, "denver": 2, "huerfano": 3, "las animas": 3, "el paso": 4, "teller": 4,
    "clear creek": 5, "eagle": 5, "lake": 5, "summit": 5, "archuleta": 6, "la plata": 6, "san juan": 6,
    "delta": 7, "gunnison": 7, "montrose": 7, "ouray": 7, "san miguel": 7, "hinsdale": 7, "jackson": 8,
    "larimer": 8, "garfield": 9, "pitkin": 9, "rio blanco": 9, "pueblo": 10, "chaffee": 11, "custer": 11,
    "fremont": 11, "park": 11, "alamosa": 12, "conejos": 12, "costilla": 12, "mineral": 12, "rio grande": 12,
    "saguache": 12, "kit carson": 13, "logan": 13, "morgan": 13, "phillips": 13, "sedgwick": 13, "washington": 13,
    "yuma": 13, "grand": 14, "moffat": 14, "routt": 14, "baca": 15, "cheyenne": 15, "kiowa": 15, "prowers": 15,
    "bent": 16, "crowley": 16, "otero": 16, "adams": 17, "broomfield": 17, "arapahoe": 18, "douglas": 18,
    "elbert": 18, "lincoln": 18, "weld": 19, "boulder": 20, "mesa": 21, "dolores": 22, "montezuma": 22,
}
# well-known towns -> county, for a subject whose court is not known yet
CO_TOWN_COUNTY = {"frederick": "weld", "greeley": "weld", "firestone": "weld", "erie": "weld", "evans": "weld",
                  "fort collins": "larimer", "loveland": "larimer", "colorado springs": "el paso",
                  "aurora": "arapahoe", "boulder": "boulder", "longmont": "boulder", "golden": "jefferson",
                  "lakewood": "jefferson", "pueblo": "pueblo", "grand junction": "mesa", "brighton": "adams",
                  "castle rock": "douglas", "denver": "denver"}
FOLDER = "www.courts.state.co.us/userfiles/file/Court_Probation/{district}_Judicial_District/caseofinterest/{case}/"
NEW_SITE = "www.coloradojudicial.gov/sites/default/files/"
# filing kinds, in the order they are worth reading
DOC_KINDS = [("affidavit", r"affidavit|warrant"), ("filing", r"complaint|information|charg"),
             ("filing", r"plea|disposition|agreement"), ("filing", r"sentenc|mittimus|judgment|judgement"),
             ("filing", r"register of actions|docket"), ("filing", r"order|motion|ruling|minute"),
             ("autopsy", r"autopsy|coroner"), ("press", r"press|release|statement")]


def ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def full_case_number(c: str) -> str | None:
    """'18CR2003' / '18-CR-2003' / '2018CR2003' -> '2018CR2003' (the form the court's folders use)."""
    k = identity.case_key(c)
    if not k or identity.case_court(k) != "state":
        return None
    yy, kind, num = k
    year = int(yy)
    year += 2000 if year < 50 else 1900
    return f"{year}{kind.upper()}{num}"


def colorado_county(case) -> str | None:
    ids = identity.subject_identifiers(case)
    for j in ids.get("jurisdiction", []):
        m = re.search(r"\b([a-z][a-z ]+?) county\b", fold(j))
        if m and m.group(1).strip() in CO_COUNTY_DISTRICT:
            return m.group(1).strip()
    for t in ids.get("loc", []):
        if fold(t) in CO_TOWN_COUNTY:
            return CO_TOWN_COUNTY[fold(t)]
    return None


def colorado_folders(case) -> list[dict]:
    """The court's case-document folders for the subject's Colorado case numbers."""
    ids = identity.subject_identifiers(case)
    if ids.get("state") != "CO":
        return []
    county = colorado_county(case)
    if not county:
        return []
    district = ordinal(CO_COUNTY_DISTRICT[county])
    out, seen = [], set()
    for c in ids.get("case_numbers", []):
        full = full_case_number(c)
        if full and full not in seen:
            seen.add(full)
            out.append({"case_number": full, "county": county, "district": district,
                        "prefix": FOLDER.format(district=district, case=full),
                        "court": f"{county.title()} County District Court ({district} Judicial District, Colorado)"})
    return out


def kind_of(title: str) -> str:
    t = title.lower()
    for kind, rx in DOC_KINDS:
        if re.search(rx, t):
            return kind
    return "filing"


def _rank(title: str) -> int:
    t = title.lower()
    for i, (_, rx) in enumerate(DOC_KINDS):
        if re.search(rx, t):
            return i
    return len(DOC_KINDS)


def _cdx_rows(f, params: dict, purpose: str) -> list[dict] | None:
    """Wayback CDX rows, or None when the index could not be read (source unavailable, not 'none found')."""
    from net import FetchRefused
    try:
        r = f.get("https://web.archive.org/cdx/search/cdx", params=params, store=True, purpose=purpose)
    except (FetchRefused, OSError):
        return None
    if r.status >= 400 or not r.body.strip().startswith(b"["):
        return None
    rows = r.json()
    return [dict(zip(rows[0], row)) for row in rows[1:]] if rows else []


def list_colorado_documents(case, f, limit: int = 60) -> tuple[list[dict], list[str]]:
    """(documents, notes). Each document: url (the court's own address), archived (a Wayback copy), title, date,
    case_number, court, kind. notes say which searches could not run."""
    docs, notes, seen = [], [], set()
    for fo in colorado_folders(case):
        rows = _cdx_rows(f, {"url": fo["prefix"], "matchType": "prefix", "output": "json",
                             "fl": "timestamp,original,mimetype,statuscode", "filter": "statuscode:200",
                             "collapse": "urlkey", "limit": str(limit)},
                         f"court docket {fo['case_number']} (Colorado Judicial Branch case documents)")
        if rows is None:
            notes.append(f"Colorado Judicial Branch documents for {fo['case_number']}: Internet Archive index "
                         f"unavailable (source unavailable, rerun later)")
            continue
        if not rows:
            notes.append(f"Colorado Judicial Branch documents for {fo['case_number']}: no archived folder found")
        for d in rows:
            orig = re.sub(r":80/", "/", d["original"]).replace("http://", "https://", 1)
            if orig in seen or orig.rstrip("/").endswith(fo["case_number"]):
                continue
            seen.add(orig)
            title = urllib.parse.unquote(orig.rsplit("/", 1)[-1])
            docs.append({"url": orig, "archived": f"https://web.archive.org/web/{d['timestamp']}id_/{d['original']}",
                         "title": re.sub(r"\.(pdf|docx?)$", "", title, flags=re.I).strip() or title,
                         "file_type": (title.rsplit(".", 1)[-1].lower() if "." in title else d.get("mimetype", "")),
                         "date": d["timestamp"][:8], "case_number": fo["case_number"], "court": fo["court"],
                         "kind": kind_of(title), "source": "Colorado Judicial Branch (cases of interest)"})
        # the newer site: files whose name carries the case number
        num = fo["case_number"]
        rx = "|".join(re.escape(x) for x in dict.fromkeys([num, num[2:], f"{num[2:4]}CR{num[6:]}"]))  # fixed order: the URL is a replay key
        rows = _cdx_rows(f, {"url": NEW_SITE, "matchType": "prefix", "output": "json",
                             "fl": "timestamp,original,mimetype,statuscode",
                             "filter": [f"original:(?i).*({rx}).*", "statuscode:200"], "collapse": "urlkey",
                             "limit": "30"}, f"court docket {num} (coloradojudicial.gov files)")
        for d in rows or []:
            orig = re.sub(r":80/", "/", d["original"]).replace("http://", "https://", 1)
            if orig in seen:
                continue
            seen.add(orig)
            title = urllib.parse.unquote(orig.rsplit("/", 1)[-1])
            docs.append({"url": orig, "archived": f"https://web.archive.org/web/{d['timestamp']}id_/{d['original']}",
                         "title": re.sub(r"\.(pdf|docx?)$", "", title, flags=re.I).strip(), "date": d["timestamp"][:8],
                         "file_type": title.rsplit(".", 1)[-1].lower() if "." in title else "", "case_number": num,
                         "court": fo["court"], "kind": kind_of(title), "source": "Colorado Judicial Branch"})
    docs.sort(key=lambda d: (_rank(d["title"]), d["title"]))
    return docs, notes
