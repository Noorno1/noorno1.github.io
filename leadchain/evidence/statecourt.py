"""State court portals.

Colorado Judicial Branch: the court's own public case documents for the subject's case number (cases of interest
folder, listed from the Internet Archive index; see courtdocs.py) are catalogued: filings, affidavits, orders.
Court-issued orders are public domain (government edicts doctrine); filings by the parties are public records with
an unestablished copyright status (links only). Nothing behind a login or a fee is touched.

Every other state: a link-only entry with the portal and the search to run by hand.
"""
from __future__ import annotations

import re

import courtdocs
import identity
from discover import STATE_COURTS

from .base import Adapter, SourceUnavailable
from .model import Item

COURT_ISSUED = re.compile(r"(?i)\b(order|judgment|judgement|sentenc|mittimus|register of actions|minute|ruling|"
                          r"decision|findings|verdict)\b")


def courtlistable(docs: list[dict]) -> list[dict]:
    """One entry per case folder that listed documents: case number, court, folder prefix, document count."""
    out: dict[str, dict] = {}
    for d in docs:
        if "/caseofinterest/" not in d["url"]:
            continue
        prefix = d["url"].split("://", 1)[-1].rsplit("/", 1)[0] + "/"
        e = out.setdefault(prefix, {"case_number": d["case_number"], "court": d["court"], "prefix": prefix, "n": 0})
        e["n"] += 1
    return list(out.values())


class StateCourt(Adapter):
    name = "statecourt"

    def search(self):
        ids = identity.subject_identifiers(self.case)
        st = ids.get("state")
        name = self.case.subject["name"]
        if st and st in STATE_COURTS and st != "CO":
            label, url = STATE_COURTS[st]
            self.result.manual.append(f"{label}: {url} — search '{name}'"
                                      + (f" and case {', '.join(ids['case_numbers'])}" if ids.get("case_numbers") else ""))
        if st != "CO":
            self.result.reason = "no free open document search for this state: check by hand (see list)"
            return
        if not courtdocs.colorado_folders(self.case):
            self.result.manual.append(f"{STATE_COURTS['CO'][0]}: {STATE_COURTS['CO'][1]} — search '{name}' "
                                      f"(no case number or county known yet: run ./lc lookup first)")
            self.result.reason = "no case number and county known yet"
            return
        docs, notes = courtdocs.list_colorado_documents(self.case, self.f)
        self.result.requests += len(courtdocs.colorado_folders(self.case)) * 2
        if not docs and any("unavailable" in n for n in notes):
            raise SourceUnavailable("; ".join(notes))
        for fo in courtdocs.colorado_folders(self.case):
            self.result.manual.append(f"Colorado Judicial Branch, case {fo['case_number']} ({fo['court']}): the "
                                      f"full register of actions is not online for free; ask the clerk "
                                      f"(Colorado Criminal Justice Records Act) — see the request drafts")
        for fo in courtlistable(docs):
            # the court's own case folder: the docket page of the case of interest (court-filed, listed by the court
            # under the case number, so anchored by case number + court)
            self.add(Item("docket", f"Case {fo['case_number']}, {fo['court']}: the court's case-of-interest document "
                                    f"folder ({fo['n']} document(s) listed)",
                          "https://" + fo["prefix"], "Colorado Judicial Branch", "statecourt",
                          agency_or_court=fo["court"], case_number=fo["case_number"], file_type="html",
                          public_record_status="court-filed", licence="unknown",
                          use_notes="court docket folder (the court's own listing); archived index of the folder",
                          found_by="evidence:statecourt"))
        for d in docs:
            issued = bool(COURT_ISSUED.search(d["title"]))
            self.add(Item(d["kind"] if d["kind"] in ("filing", "affidavit", "autopsy", "press") else "filing",
                          f"{d['title']} ({d['court']}, case {d['case_number']})", d["url"], d["source"], "statecourt",
                          agency_or_court=d["court"], case_number=d["case_number"],
                          date_published=(f"{d['date'][:4]}-{d['date'][4:6]}-{d['date'][6:8]}"
                                          if len(d.get("date") or "") == 8 else ""),
                          file_type=d.get("file_type", ""), public_record_status="court-filed",
                          licence="public-domain" if issued else "unknown",
                          use_notes=("court-issued document (government edicts doctrine)" if issued else
                                     "filed in court and published by the court; copyright of the filing not "
                                     "established (link only)") + f"; archived copy: {d['archived']}",
                          found_by="evidence:statecourt", notes="; ".join(notes)))
        if not docs:
            self.result.reason = "; ".join(notes) or "no public documents listed"
