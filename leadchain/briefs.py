"""U7 (usefulness bench): the two hand-off files (plain code, no LLM).

scribe-brief.md (crime profile): for a script writer, from VERIFIED facts only, ordered by the acts of a true-crime
episode (cold open, normal life, criminal, plan, crime, investigation, mistake + capture, interrogation, verdict +
sentence, aftermath, hook). Timeline, charges / plea / sentence card, court, judge, case numbers, prosecutor, where
the subject is now, documents and videos with their licence labels, quotes with their source. Protected people
appear as roles only (case.redact_output), never by name. Nothing is padded: a short timeline says so.

outreach-card.md (sales-prospect profile): company, decision-maker and role, website, services, public business
contact, ONE evidenced pain point (URL and the date it was checked), an opener of at most 90 words marked DRAFT
(never sent: Tabish approves and sends), and a dedupe check against ~/n8n/data/leads.csv, read only. No private
data, no invented past projects.

Never in either file: dark-web (robin) leads, T4 items, anything needs-public-confirm.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from guardrails import N8N_LEADS
from store import now_iso, safe_write
from tiers import registered_domain

ACTS = ["Cold open", "Normal life", "Criminal", "Plan", "Crime", "Investigation", "Mistake + capture",
        "Interrogation", "Verdict + sentence", "Aftermath", "Hook"]
EVENT_ACT = {"sentence": "Verdict + sentence", "conviction": "Verdict + sentence", "plea": "Verdict + sentence",
             "acquittal": "Verdict + sentence", "trial": "Verdict + sentence", "mistrial": "Verdict + sentence",
             "reversal": "Aftermath", "appeal": "Aftermath", "cert_denied": "Aftermath", "habeas": "Aftermath",
             "release": "Aftermath", "transfer": "Aftermath", "arrest": "Mistake + capture", "wanted": "Mistake + capture",
             "charge": "Investigation", "filing": "Investigation", "venue_change": "Investigation"}
# claims without an event: the first matching rule decides the act
ACT_RULES = [
    ("Interrogation", r"(?i)interview(?:ed)? (?:by|with) (?:the )?(?:police|investigators|detectives|agents|FBI|CBI)|"
                      r"interrogat|\bconfess|polygraph|told (?:police|investigators|detectives|agents)"),
    ("Mistake + capture", r"(?i)footage|surveillance|security camera|\bDNA\b|phone records|cell(?:phone)? data|"
                          r"gave police|evidence (?:showed|linked)|tip (?:led|from)"),
    ("Aftermath", r"(?i)transferred to|moved to (?:a )?(?:prison|correctional|[A-Z]\w+ (?:Correctional|State Prison))|"
                  r"\bserving\b|parole|appeal|documentar|interview from prison"),
    ("Plan", r"(?i)\bplann?(?:ed|ing)?\b|premeditat|solicit|\bhired\b|hit ?man|arrang(?:ed|ing)|\baffair\b|motive"),
    ("Crime", r"(?i)\bkill(?:ed|ing)?\b|murder(?:ed)?|strangl|\bshot\b|stabb|\bdied\b|death of|bod(?:y|ies) (?:was|were) "
              r"found|disappear|reported missing"),
    ("Investigation", r"(?i)investigat|detective|\bagents?\b|\bsearch(?:ed)?\b|police (?:said|found)|missing[- ]person"),
    ("Criminal", r"(?i)prior (?:arrest|conviction|record)|previously (?:arrested|convicted|charged)|criminal history"),
    ("Normal life", r"(?i)\bworked\b|employ|\bjob\b|career|grew up|\bborn in\b|lived in|graduat|\bcompany\b|operator"),
]
FAMILY_RE = re.compile(r"(?i)\b(?:wife|husband|daughters?|sons?|children|kids|mother|father|brother|sister|family|"
                       r"parents?|in-laws?)\b")
QUOTE_RE = re.compile(r"[“\"]([^”\"]{12,300})[”\"]")


def excluded(lead) -> bool:
    """D4: dark-web leads, T4 items and anything waiting on public confirmation never reach a hand-off file."""
    fb = (lead.found_by or "").lower()
    return (fb.startswith(("robin", "darkweb")) or lead.source_tier == "T4" or lead.status == "needs-public-confirm"
            or "found_by=robin" in (lead.notes or ""))


def _src(lead) -> str:
    return f"[{lead.source_tier} {registered_domain(lead.source_url)}]({lead.source_url})" if lead.source_url else "no source"


def _same(lead) -> str:
    return re.sub(r"\W+", " ", (lead.summary or "").lower()).strip()[:160]


def _lines(leads: list, limit: int = 8, width: int = 260) -> list[str]:
    """One line per statement; the same sentence from several sources is one line with all of them."""
    groups: dict[str, list] = {}
    for l in leads:
        groups.setdefault(_same(l), []).append(l)
    return [f"- {g[0].summary[:width]} ({'; '.join(_src(x) for x in g[:3])})" for g in list(groups.values())[:limit]]


def verified_claims(case) -> list:
    import report
    return [l for l in sorted(case.leads.values(), key=lambda x: x.lead_id)
            if l.status == "verified" and report.is_fact(l) and not excluded(l) and l.type == "claim"]


def act_of(lead, kv: dict | None = None) -> str | None:
    ev = (kv or {}).get("event")
    if ev in EVENT_ACT:
        return EVENT_ACT[ev]
    for act, rx in ACT_RULES:
        if re.search(rx, lead.summary or ""):
            if act == "Normal life" and FAMILY_RE.search(lead.summary):
                return None  # the subject's normal life, never family details
            return act
    return None


# ---------------------------------------------------------------- crime: scribe-brief.md
def build_scribe_brief(case) -> str:
    import crimerecord
    import evidence.core as ev_core
    name = case.subject["name"]
    dg = crimerecord.record_digest(case)
    merged = [(k, m) for k, m in dg["merged"].items() if not all(excluded(l) for l in m["leads"])]
    # one line per (day, event): several merged entries for the same plea are one event with all their sources
    days: dict[tuple, dict] = {}
    for k, m in merged:
        w = m["kv"].get("when")
        if not w:
            continue
        d = days.setdefault((w, k[0]), {"kv": m["kv"], "leads": []})
        d["leads"] += [l for l in m["leads"] if l not in d["leads"]]
    timeline = sorted(((w, ev, m) for (w, ev), m in days.items()), key=lambda x: x[0])
    facts = [r for r in crimerecord.case_fact_rows(case) if r["verified"] and not all(excluded(l) for l in r["leads"])]

    def fact(key):
        return [r for r in facts if r["key"] == key]

    L = [f"# Scribe brief: {name}", "",
         f"_Generated {now_iso()} by LeadChain from verified facts only (two or more independent sources, identity "
         f"matched by two anchors). Protected people appear as roles, never by name. Unverified material is not "
         f"here: see record.md._", ""]
    # card
    L += ["## Case card", ""]
    card = [("Charges", fact("charges")), ("Sentence", fact("sentence") + fact("sentence_terms")),
            ("Court", fact("courts")), ("Judge", fact("judges")), ("Case numbers", fact("case_numbers")),
            ("Prosecutor", fact("prosecutors") + fact("prosecutor_offices")),
            ("Investigating agencies", fact("agencies"))]
    for label, rows in card:
        L.append(f"- **{label}:** " + ("; ".join(f"{r['value']} ({_src(r['leads'][0])})" for r in rows)
                                         if rows else "_not verified_"))
    pleas = [(w, m) for w, ev, m in timeline if ev == "plea"]
    L.append(f"- **Plea:** " + ("; ".join(f"{w}: {m['kv'].get('what') or m['leads'][0].summary[:140]} "
                                          f"({_src(m['leads'][0])})" for w, m in pleas) if pleas else "_not verified_"))
    now = fact("facilities") + fact("custody_state")
    doc_pages = [l for l in case.leads.values() if "DOC detail page" in (l.notes or "") and
                 "counts: the page itself matches two anchors" in (l.notes or "")]
    L.append("- **Where the subject is now:** " + ("; ".join(f"{r['label']}: {r['value']} ({_src(r['leads'][0])})"
                                                           for r in now) if now else "_not verified_")
             + ("".join(f"; corrections record (person page): {_src(l)}" for l in doc_pages)))
    # timeline
    L += ["", "## Timeline (verified, dated)", ""]
    for w, ev, m in timeline:
        L.append(f"- **{w}** — {crimerecord.EVENT_LABEL.get(ev, ev)}: {m['kv'].get('what') or m['leads'][0].summary[:200]} "
                 f"({'; '.join(_src(l) for l in m['leads'][:3])})")
    if len(timeline) < 8:
        L.append(f"- _Only {len(timeline)} verified dated event(s) (the brief wants 8 or more). The rest need a second "
                 f"independent source first; nothing is filled in._")
    # acts
    claims = verified_claims(case)
    by_act: dict[str, list] = {a: [] for a in ACTS}
    ev_kv = {}
    for l, kv in crimerecord._events(case):
        ev_kv[l.lead_id] = kv
    for l in claims:
        act = act_of(l, ev_kv.get(l.lead_id))
        if act:
            by_act[act].append(l)
    for w, ev, m in timeline:  # merged events not already placed by their lead
        act = EVENT_ACT.get(ev)
        if act and not any(x.lead_id == m["leads"][0].lead_id for x in by_act[act]):
            by_act[act].append(m["leads"][0])
    if timeline:
        sent = [t for t in timeline if t[1] == "sentence"]
        open_ = sent[-1] if sent else timeline[-1]
        by_act["Cold open"] = [open_[2]["leads"][0]]
        later = [t for t in timeline if t[0] > open_[0]]  # the hook: where the story stands now
        by_act["Hook"] = [later[-1][2]["leads"][0]] if later else by_act["Aftermath"][-1:]
    L += ["", "## By act", ""]
    for act in ACTS:
        L += [f"### {act}", ""]
        rows = by_act[act]
        L += _lines(rows)
        if act == "Hook" and timeline:
            L.append(f"- _Open threads: {len(dg.get('pending') or [])} matched but unverified item(s) in record.md._")
        if not rows:
            L.append("- _No verified fact for this act._")
        L.append("")
    # quotes
    quotes = [(m.group(1), l) for l in claims for m in [QUOTE_RE.search(l.summary)] if m]
    L += ["## Quotes (verified sources)", ""]
    L += [f"- “{q}” — {_src(l)}" for q, l in quotes[:10]] or ["- _No verified quote._"]
    # documents and videos
    L += ["", "## Documents and videos (with licence labels)", ""]
    docs = [l for l in case.leads.values() if l.found_by == "record:docket" and l.type == "document"
            and "identity=matched" in (l.notes or "") and not excluded(l)]
    for l in sorted(docs, key=lambda x: x.lead_id):
        label = next((p for p in (l.notes or "").split("; ") if p.startswith(("copy of court opinion", "free RECAP",
                                                                              "public-record copy"))), "")
        L.append(f"- Court document: {l.summary[:160]} ({_src(l)}) — licence: court record (public; "
                 f"government edicts doctrine for court-issued documents){'; ' + label if label else ''}")
    try:
        items = [i for i in ev_core.list_items(case) if i.identity_status == "matched" and i.kind != "portal"]
    except Exception:  # no evidence catalog yet
        items = []
    for i in items[:25]:
        L.append(f"- {i.kind}: {i.title[:140]} <{i.url}> — licence: {i.licence}"
                 f"{'; ' + i.use_notes[:120] if i.use_notes else ''}")
    if not docs and not items:
        L.append("- _None catalogued (run `./lc evidence discover " + case.slug + "`)._")
    # roles
    prot = case.meta.get("protected") or []
    L += ["", "## Protected people (roles only)", ""]
    L += sorted({f"- {p.get('redact_as') or p.get('role', 'protected person')}" for p in prot}) or ["- _None listed._"]
    L += ["", "_Every line above cites its source. Check record.md before broadcast: verification can change when "
              "the case is run again._", ""]
    return "\n".join(L)


def write_scribe_brief(case) -> Path:
    if case.profile != "crime":
        raise ValueError("scribe-brief.md is for the crime profile")
    return safe_write(case.dir / "scribe-brief.md", case.redact_output(build_scribe_brief(case)))


# ---------------------------------------------------------------- sales: outreach-card.md
SERVICE_RE = re.compile(r"(?i)\b(?:we offer|offers?|offering|services? (?:include|such as)|specialis(?:e|es|ing) in|"
                        r"speciali[sz](?:e|es|ing) in|provides?|providing)\b\s+([^.]{6,160})")
PAIN_RE = re.compile(r"(?i)\b(?:long wait(?:ing)? times?|waiting list|hard to (?:book|reach|get an appointment)|"
                     r"no online booking|(?:now )?hiring|recruiting|we are looking for|expan(?:d|ding|sion)|"
                     r"new (?:branch|clinic|location|site)|opening soon|complain(?:t|ts|ed)|slow (?:response|service)|"
                     r"(?:site|website) (?:is )?(?:down|under construction|outdated)|closed temporarily|"
                     r"limited (?:hours|availability)|fully booked)\b")
ROLE_EMAIL_RE = re.compile(r"\b(?:info|hello|contact|enquiries|inquiries|bookings?|reception|appointments|admin|"
                           r"sales|office)@[\w-]+(?:\.[\w-]+)+\b", re.I)


def contacted_before(company: str, domain: str, path: Path = N8N_LEADS) -> str | None:
    """'already contacted on <date>' from ~/n8n/data/leads.csv, READ ONLY. None when absent or not listed."""
    from intl import fold
    if not path.exists():
        return None
    want = {fold(company)} if company else set()
    dom = registered_domain(domain) if domain else ""
    with path.open(encoding="utf-8", errors="replace", newline="") as fh:  # opened for reading only
        for row in csv.DictReader(fh):
            low = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            names = {fold(low.get(k, "")) for k in ("company", "business", "name", "company_name", "organisation",
                                                     "organization") if low.get(k)}
            sites = {registered_domain(low.get(k, "")) for k in ("domain", "website", "url", "site") if low.get(k)}
            if (want & names) or (dom and dom in sites):
                when = next((low[k] for k in ("contacted_at", "contacted", "last_contact", "last_contacted", "sent_at",
                                              "date_contacted", "date", "created_at") if low.get(k)), "")
                return when or "an unrecorded date"
    return None


def build_outreach_card(case, leads_csv: Path = N8N_LEADS) -> str:
    import report
    m = case.meta
    biz = m.get("business") or {}
    person = m["subject"]["name"]
    leads = [l for l in sorted(case.leads.values(), key=lambda x: x.lead_id) if not excluded(l)
             and l.status not in ("dead", "not-subject", "namesake?")]
    dom = registered_domain(biz.get("domain") or "")
    site = [l for l in leads if dom and registered_domain(l.source_url) == dom]
    role_claims = [l for l in leads if l.type == "claim" and person.split()[-1].lower() in l.summary.lower()
                   and report.ROLE_RE.search(l.summary)]
    role_claims.sort(key=lambda l: (l.status != "verified", {"T1": 0, "T2": 1, "T3": 2}.get(l.source_tier, 3)))
    services = []
    for l in site:
        for sm in SERVICE_RE.finditer(l.summary):
            services.append((sm.group(1).strip(" ,;:"), l))
    contacts = sorted({e.lower() for l in site for e in ROLE_EMAIL_RE.findall(l.summary + " " + (l.notes or ""))})
    contact_pages = [l for l in site if re.search(r"(?i)contact|book|appointment", l.source_url)]
    pains = []
    for l in leads:
        if l.type in ("claim", "document", "mention") and PAIN_RE.search(l.summary):
            ev = next((e for e in case.evidence_for(l.lead_id) if e.fetched_at), None)
            if ev:
                pains.append((l, ev))
    pains.sort(key=lambda x: ({"T1": 0, "T2": 1, "T3": 2}.get(x[0].source_tier, 3), x[0].status != "verified"))
    seen = contacted_before(biz.get("name", ""), biz.get("domain", ""), leads_csv)
    L = [f"# Outreach card: {biz.get('name') or m['case_name']}", "",
         f"_Generated {now_iso()} by LeadChain. Business identity only: no private data. The opener is a DRAFT: "
         f"nothing is sent; Tabish approves and sends._", ""]
    if seen:
        L += [f"> **Already contacted on {seen}** (~/n8n/data/leads.csv, read only). Do not send a first-contact "
              f"message.", ""]
    else:
        L += ["_Dedupe: not found in ~/n8n/data/leads.csv (read only)" + ("" if leads_csv.exists() else
                                                                           ", file not present on this machine") + "._",
              ""]
    L += ["## Company", "", f"- **Company:** {biz.get('name') or '—'}",
          f"- **Website:** https://{biz.get('domain')}/" if biz.get("domain") else "- **Website:** unknown"]
    L.append("- **Services:** " + ("; ".join(f"{s} ({_src(l)})" for s, l in services[:4]) if services
                                   else "_not stated on a fetched page_"))
    L.append("- **Public business contact:** " + ", ".join(
        contacts + [f"contact page <{l.source_url}>" for l in contact_pages[:1]]) if (contacts or contact_pages)
        else "- **Public business contact:** _the website's contact page (none fetched yet)_")
    L += ["", "## Decision-maker", "", f"- **Name:** {person}"]
    if role_claims:
        r = report.ROLE_RE.search(role_claims[0].summary).group(0)
        L.append(f"- **Role:** {r} ({role_claims[0].status}; {_src(role_claims[0])})")
    else:
        L.append("- **Role:** _not confirmed by a public source_")
    L += ["", "## Pain point (one, evidenced)", ""]
    if pains:
        l, ev = pains[0]
        L.append(f"- “{l.summary[:240]}” — <{l.source_url}> (checked {ev.fetched_at[:10]}; {l.source_tier}, {l.status})")
    else:
        L.append("- _No evidenced pain point on a fetched page. None is invented: ask, do not assume._")
    # the opener: a template filled only with evidenced facts (no invented past projects or results)
    first = person.split()[0]
    svc = services[0][0] if services else ""
    pain_line = ""
    if pains:
        hit = PAIN_RE.search(pains[0][0].summary).group(0).lower()
        pain_line = f" I noticed {biz.get('name') or 'your team'} mentions {hit} on a public page."
    opener = (f"Hi {first}, I came across {biz.get('name') or 'your company'}"
              + (f" and your work in {svc}" if svc else "") + "." + pain_line
              + " I help teams like yours with this and would value 15 minutes to hear how you handle it today. "
                "Would next week suit you?")
    words = opener.split()
    if len(words) > 90:
        opener = " ".join(words[:90])
    L += ["", "## Opener — DRAFT (never sent)", "", f"> {opener}", "",
          f"_{len(opener.split())} words (limit 90). Edit before sending. No past projects or results are claimed._", ""]
    return "\n".join(L)


def write_outreach_card(case, leads_csv: Path = N8N_LEADS) -> Path:
    if case.profile != "sales-prospect":
        raise ValueError("outreach-card.md is for the sales-prospect profile")
    return safe_write(case.dir / "outreach-card.md", case.redact_output(build_outreach_card(case, leads_csv)))
