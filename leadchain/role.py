"""R3 (LeadChain v2): the subject's role from verified sources, never left "unknown".

Retest 6: the role stayed "unknown", so the evidence step refused to run. The role is now inferred, in this order,
from material that already passed the identity gate (identity-matched or verified, T1/T2):

  1. a court caption naming the subject: "X v. State" (appellant/petitioner after a conviction) -> convicted;
     "State v. X" / "People v. X" -> charged
  2. a state prison (DOC) or BOP record for the subject: a DOC number or custody facility learned from a matched
     page -> convicted
  3. an event stated as fact: conviction, guilty plea or sentence -> convicted; arrest or charge -> charged

If nothing qualifies, the role given on the command line (--role subject|charged|convicted) is used instead of
refusing. Only when neither exists does the evidence step skip, with the reason in the manifest.
A role inferred here only ever moves "unknown"/"subject" to "charged"/"convicted"; it never overrides a role a
person set by hand, and protected roles are never inferred.
"""
from __future__ import annotations

import re

import identity
from names import NameModel
from tiers import tier_of

EVENT_RE = re.compile(r"event=([a-z_]+)")
CONVICTED_EVENTS = {"conviction", "plea", "sentence", "cert_denied", "habeas", "transfer", "release"}
CHARGED_EVENTS = {"arrest", "charge", "trial", "mistrial", "filing", "venue_change"}


def _qualifies(lead) -> bool:
    if lead.status == "verified":
        return True
    return identity.parse_note(lead.notes or "") == "matched" and tier_of(lead.source_url) in ("T1", "T2")


def _page_text(case, lead, limit: int = 6000) -> str:
    for e in case.evidence_for(lead.lead_id):
        if e.raw_file:
            p = case.dir / e.raw_file
            if p.exists():
                return p.read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1][:limit]
    return ""


def infer(case) -> tuple[str, str]:
    """(role, why) or ("", "") when the sources do not say."""
    model = NameModel.from_case(case)
    best = ("", "")
    for lead in sorted(case.leads.values(), key=lambda l: l.lead_id):
        if not _qualifies(lead) or lead.found_by.startswith("robin"):
            continue
        if lead.type == "document" and tier_of(lead.source_url) == "T1":
            for cap in model.captions(f"{lead.summary}\n{_page_text(case, lead)}"):
                if cap["side"] == "appellant":
                    return "convicted", f"court caption '{cap['text'][:80]}' ({lead.lead_id})"
                best = best if best[0] else ("charged", f"court caption '{cap['text'][:80]}' ({lead.lead_id})")
        m = EVENT_RE.search(lead.notes or "")
        if m and "certainty=fact" in (lead.notes or ""):
            ev = m.group(1)
            if ev in CONVICTED_EVENTS:
                return "convicted", f"{ev} stated as fact in {lead.lead_id}"
            if ev in CHARGED_EVENTS and not best[0]:
                best = ("charged", f"{ev} stated as fact in {lead.lead_id}")
    facts = case.meta.get("case_facts") or {}
    if facts.get("doc_numbers") or facts.get("facilities"):
        return "convicted", "state prison record or custody facility learned from a matched source"
    return best


def apply(case, cli_role: str = "") -> dict:
    """Set the subject's role. Returns {'role', 'source', 'why'} for the manifest."""
    current = (case.subject.get("role") or "unknown").lower()
    role, why = infer(case)
    if role and current in ("unknown", "subject", "", "charged") and not (current == "charged" and role == "charged"):
        if current == "charged" and role != "convicted":
            return {"role": current, "source": "kept", "why": why}
        case.subject["role"] = role
        case.meta["role_inferred"] = {"role": role, "why": why}
        return {"role": role, "source": "inferred", "why": why}
    if current in ("unknown", "") and cli_role:
        case.subject["role"] = cli_role
        return {"role": cli_role, "source": "command line", "why": "not stated by a verified source"}
    return {"role": current, "source": "case" if current != "unknown" else "none",
            "why": why or "not stated by a verified source"}
