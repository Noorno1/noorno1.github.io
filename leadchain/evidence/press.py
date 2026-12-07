"""Press re-hosts of released case material (retest 5, G1).

Newsrooms (Denver7, 9News, KOAA, the Greeley Tribune, ...) often re-host what an agency or court released: the
discovery files, body-camera video, interview recordings. Those pages are catalogued as press items, LINK ONLY,
copyrighted third-party material, each pointing at the primary release it copies (core.link_rehosts). The primary
release (the district attorney's or the court's own page) stays the source of record.

No request is made: the pages are the case's own fetched, identity-matched or verified news leads (./lc lookup), and
their stored (redacted) text says whether they carry released material.
"""
from __future__ import annotations

import re

import identity
from tiers import registered_domain, tier_of

from .base import Adapter
from .model import Item

RELEASE_RE = re.compile(r"(?i)\b(discovery (?:documents|files|released|release)|documents? (?:were |was )?released|"
                        r"released (?:the )?(?:documents|video|videos|audio|recordings|footage|case file|discovery)|"
                        r"body[- ]?(?:cam|camera|worn camera) (?:video|footage)|interview (?:video|recording)|"
                        r"case file|hundreds of pages|\d[\d,]* pages)\b")


class Press(Adapter):
    name = "press"

    def search(self):
        seen = set()
        for lead in sorted(self.case.leads.values(), key=lambda l: l.lead_id):
            if lead.type not in ("document", "mention") or not lead.source_url.startswith("http"):
                continue
            if tier_of(lead.source_url) != "T2" or lead.status in ("not-subject", "dead", "namesake?"):
                continue
            ident = identity.parse_note(lead.notes)
            if not (ident == "matched" or (lead.status == "verified" and "verified by agreement" in lead.notes)):
                continue
            if lead.source_url in seen:
                continue
            text = self._text(lead)
            m = RELEASE_RE.search(f"{lead.summary} {text[:20000]}")
            if not m:
                continue
            seen.add(lead.source_url)
            dom = registered_domain(lead.source_url)
            when = identity.source_date(text, lead.source_url)
            self.add(Item("press", lead.summary[:200], lead.source_url, dom, "press",
                          date_published=when.isoformat() if when else "", file_type="html",
                          public_record_status="copyrighted-third-party", licence="all-rights-reserved",
                          use_notes=f"{dom}: newsroom re-host of released case material — link only, never "
                                    f"downloaded; the primary release is the source of record",
                          found_by="evidence:press", notes=f"from lead {lead.lead_id} ({ident or 'agreement'}); "
                                                           f"mentions: {m.group(0)[:60]}",
                          context=f"{lead.summary}. {text[:3000]}"), text[:6000],
                     preset=("matched", f"identity from lead {lead.lead_id}"))

    def _text(self, lead) -> str:
        for e in self.case.evidence_for(lead.lead_id):
            if e.raw_file and (self.case.dir / e.raw_file).exists():
                return (self.case.dir / e.raw_file).read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1]
        return ""
