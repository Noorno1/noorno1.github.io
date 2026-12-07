"""CourtListener / RECAP (Free Law Project) API: federal dockets and the RECAP documents others already bought.

COURTLISTENER_TOKEN comes from .env. Without it the adapter is skipped and says so (it never fails the run).
The token is sent only in the Authorization header: it is never put in a URL, a log line, a cache file or a report.
A RECAP document is downloaded only when it is available for free (is_available, a storage link); a PACER purchase
is never triggered (PACER hosts are blocked in guard.py).
"""
from __future__ import annotations

import re

import config

from .base import Adapter, SourceUnavailable, kind_from_text
from .model import Item

API = "https://www.courtlistener.com/api/rest/v4/search/"
STORAGE = "https://storage.courtlistener.com/"
SITE = "https://www.courtlistener.com"


def licence_for(description: str, case_name: str) -> tuple[str, str]:
    """Court-issued documents (orders, opinions, judgments, minute entries) are not copyrightable (government edicts
    doctrine); filings by the United States are US government works; anything else is unknown."""
    d = (description or "").lower()
    if re.search(r"\b(order|opinion|judgment|judgement|minute entry|verdict|sentenc|docket)\b", d):
        return "public-domain", "court-issued document (government edicts doctrine)"
    if re.match(r"(?i)united states\b|usa\b", case_name or "") and re.search(r"indictment|complaint|information|"
                                                                            r"motion|notice|memorand", d):
        return "us-gov-work", "filed by the United States (US government work)"
    return "unknown", "party filing: public court record; copyright status not established (link only)"


class CourtListener(Adapter):
    name = "courtlistener"
    min_interval = 1.5

    def search(self):
        token = config.secret("COURTLISTENER_TOKEN")
        if not token:
            self.result.status = "skipped"
            self.result.reason = "no COURTLISTENER_TOKEN in .env (token pending): skipped, rerun once it is set"
            self.result.manual.append(f"CourtListener RECAP search by hand: {SITE}/?type=r&q=%22"
                                      f"{self.case.subject['name'].replace(' ', '+')}%22")
            return
        headers = {"Authorization": f"Token {token}"}
        names = [self.case.subject["name"]] + list(self.case.subject.get("aliases", []))[:1]
        cases = self.case.subject.get("case_numbers", []) or []
        queries = [f'"{n}"' for n in names] + [f'docketNumber:"{c}"' for c in cases[:1]]
        for q in queries:
            data = self.get(API, params={"type": "r", "q": q, "order_by": "dateFiled desc"}, headers=headers,
                            purpose=f"RECAP search {q}", as_json=True)
            self.parse(data)

    def parse(self, data: dict) -> int:
        n = 0
        for d in (data or {}).get("results", []):
            case_name = d.get("caseName") or d.get("case_name") or ""
            court = d.get("court") or d.get("court_id") or ""
            docket_no = d.get("docketNumber") or d.get("docket_number") or ""
            docket_url = SITE + (d.get("docket_absolute_url") or d.get("absolute_url") or "")
            filed = (d.get("dateFiled") or d.get("date_filed") or "")[:10]
            ctx = f"{case_name}. {court}. Docket {docket_no}."
            # retest 5, G1: a docket is listed only when the case number, the judge or the court ties it to the subject
            import identity
            ids = identity.subject_identifiers(self.case)
            anchored = identity.case_number_in(ids, docket_no) or identity.jurisdiction_in(ids, court) or \
                any(re.search(r"\b" + re.escape(j) + r"\b", identity.fold(f"{ctx} {d.get('judge') or ''}"))
                    for j in ids.get("judges") or [])
            if not anchored:
                self.result.noise += 1 + len(d.get("recap_documents") or [])
                continue
            self.add(Item("docket", f"Docket: {case_name} ({court}, {docket_no})", docket_url, "CourtListener",
                          "courtlistener", agency_or_court=court, case_number=docket_no, date_event=filed,
                          public_record_status="court-filed", licence="public-domain",
                          use_notes="docket listing (court record)", found_by="evidence:courtlistener",
                          context=ctx), ctx)
            n += 1
            for doc in d.get("recap_documents", []) or []:
                desc = doc.get("description") or doc.get("short_description") or "RECAP document"
                lic, why = licence_for(desc, case_name)
                avail = bool(doc.get("is_available")) and bool(doc.get("filepath_local"))
                url = STORAGE + doc["filepath_local"].lstrip("/") if avail else \
                    SITE + (doc.get("absolute_url") or d.get("docket_absolute_url") or "")
                note = ("free RECAP copy available" if avail else
                        "not in RECAP (only on PACER, for a fee): never bought — link only")
                self.add(Item(kind_from_text(desc, "filing") if kind_from_text(desc, "filing") in
                              ("filing", "affidavit", "autopsy", "statement", "hearing") else "filing",
                              f"{case_name}: {desc}"[:300], url, "CourtListener RECAP", "courtlistener",
                              agency_or_court=court, case_number=docket_no,
                              date_event=(doc.get("entry_date_filed") or filed or "")[:10],
                              file_type="pdf" if avail else "", public_record_status="court-filed",
                              licence=lic if avail else "unknown", use_notes=f"{why}; {note}",
                              found_by="evidence:courtlistener", context=f"{ctx} {desc}"), f"{ctx} {desc}")
                n += 1
        return n
