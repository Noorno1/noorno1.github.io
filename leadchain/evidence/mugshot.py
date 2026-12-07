"""Booking photos and corrections records, from OFFICIAL pages only (sheriff, police, corrections, court).

* A booking page is catalogued only on an official domain (Tier 1: .gov, state and county sites), only when the
  page itself publishes the photo, and only for the identity-matched subject. Aggregators and "remove for a fee"
  sites are never sources (guard.py). The agency, booking date and number (if shown) and the legal basis (if the
  page states one) are recorded. The photo itself is not downloaded here (lc evidence fetch decides by licence).
* Corrections offender locators (the state where the subject is held, and the state of conviction) are catalogued
  as links: the department's search page and the search to run.
"""
from __future__ import annotations

import re

import identity
from discover import STATE_DOC
from ingest import fetch_with_archive
from sources import ddg_available, ddg_search
from tiers import is_aggregator, tier_of

from .base import Adapter
from .model import Item

BASIS = {"CO": "Colorado Criminal Justice Records Act (C.R.S. 24-72-301 et seq.)",
         "WI": "Wisconsin public records law (Wis. Stat. 19.31-19.39)",
         "FL": "Florida public records law (Chapter 119, Florida Statutes)",
         "ID": "Idaho Public Records Act (Idaho Code 74-101 et seq.)"}
BOOKING_RE = re.compile(r"(?i)\b(booking|booked|mug ?shot|inmate|arrest(?:ee)? photo|offender)\b")
BOOKING_NO_RE = re.compile(r"(?i)\bbooking\s*(?:no\.?|number|#)\s*[:#]?\s*([A-Z0-9-]{4,})")
STATUTE_RE = re.compile(r"(?i)\b(C\.R\.S\.\s*[\d-]+(?:\.\d+)?|Wis\.\s*Stat\.\s*§*\s*[\d.]+|"
                        r"(?:Public Records|Open Records|Criminal Justice Records) Act)\b")


class Mugshot(Adapter):
    name = "mugshot"

    def search(self):
        ids = identity.subject_identifiers(self.case)
        name = self.case.subject["name"]
        states = [s for s in dict.fromkeys([ids.get("custody_state") or "", ids.get("state") or ""]) if s]
        for st in states:
            if st in STATE_DOC:
                label, url = STATE_DOC[st]
                held = st == ids.get("custody_state")
                why = ("custody state from identity-matched sources" if held else "state of conviction")
                # U4 (retest 6): a search form shows no fact. The title says what the page is, nothing more (no
                # facility, no claim that the subject is listed); it is a portal, never a booking photo or evidence.
                agency = label.split(" — ")[0]
                self.add(Item("portal", f"{agency}: offender search form (search '{name}' by hand)", url, agency,
                              "mugshot", agency_or_court=agency, public_record_status="public-record",
                              licence="unknown",
                              use_notes=f"search form (link only): not a record of the subject until a detail page "
                                        f"is fetched and matches two anchors; legal basis: "
                                        f"{BASIS.get(st, 'the state public records law')}",
                              found_by="evidence:mugshot", notes=f"why this state: {why}",
                              context=f"{name}. {label}."),
                         preset=("matched", f"portal for the {why}"))
        if not ddg_available(self.f) or self.used >= self.budget:
            self.result.manual.append(f"Official booking photo: search the arresting agency's site for '{name}' "
                                      f"(web search unavailable this run)")
            return
        for q in (f'"{name}" booking photo site:.gov', f'"{name}" sheriff booking'):
            if self.used >= self.budget:
                break
            self.used += 1
            for h in ddg_search(self.f, q, limit=10):
                u = h["url"]
                if tier_of(u) != "T1" or is_aggregator(u):
                    continue  # official domains only
                self.page(u, h.get("title", ""))

    def page(self, url: str, title: str):
        resp, how = fetch_with_archive(self.f, url, purpose="evidence:mugshot booking page")
        self.used += 1
        if resp is None or not BOOKING_RE.search(resp.text or ""):
            return
        imgs = [(src, alt) for src, alt in (resp.images or []) if BOOKING_RE.search(alt or "")
                or identity.name_spans(alt or "", self.case.subject_names())[0]]
        if not imgs:
            return  # the page itself must publish the photo
        text = resp.text
        bno = BOOKING_NO_RE.search(text)
        basis = STATUTE_RE.search(text)
        when = identity.source_date(text, url)
        item = Item("mugshot", resp.title or title or url, url, resp.title or "agency page", "mugshot",
                    agency_or_court=resp.title.split("|")[-1].strip() if resp.title else "",
                    date_event=when.isoformat() if when else "", file_type="image",  # the page publishes the photo
                    public_record_status="public-record", licence="unknown",
                    use_notes="official booking page; photo published by the agency"
                              + (f"; legal basis stated: {basis.group(1)}" if basis else "; legal basis not stated"),
                    found_by="evidence:mugshot",
                    notes=(f"booking no. {bno.group(1)}; " if bno else "") + f"photo: {imgs[0][0]}",
                    context=text[:4000])
        self.add(item, text[:8000])
        if item.identity_status != "matched":
            item.notes = "photo reference withheld: not identity-matched to the subject"  # never reuse a stranger's photo
