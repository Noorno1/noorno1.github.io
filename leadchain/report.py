"""Module 8 — report.md (all profiles) and prospect.md (sales profile).

Plain code only: everything in the report comes from leads.csv and
evidence.csv. The channel-safe section lists only verified facts with a
T1 or T2 source.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime

from extract import find_dates, parse_date
from store import NAMESAKE_LABEL, now_iso, safe_write
from tiers import registered_domain


FACT_TYPES = ("claim", "date", "place", "company", "person")


def is_fact(lead) -> bool:
    """A lead that may be reported as a fact. Record events count only when the identity matched the subject:
    a verified article about a namesake is still about someone else."""
    if lead.type not in FACT_TYPES or lead.status in ("namesake?", "not-subject"):
        return False
    from identity import parse_note
    ident = parse_note(lead.notes)
    if "verified by agreement" in (lead.notes or "") and lead.status == "verified":
        ident = "matched"  # two or more reputable sources agree, one identity-matched (bug 7)
    if ident and ident != "matched":
        return False
    if lead.found_by == "record:event" and "certainty=possible" in (lead.notes or ""):
        return False  # "could face life", or a page published before the plea: not a fact
    return not (lead.found_by == "record:event" and ident != "matched")


def namesakes(case) -> list:
    """Leads whose source names someone with the subject's name but no second identifier: not this person."""
    return sorted((l for l in case.leads.values() if l.status == "namesake?"), key=lambda l: l.lead_id)


def rejected(case) -> list:
    """Leads rejected by a hard contradiction: a different person with the subject's name (kept, labelled)."""
    return sorted((l for l in case.leads.values() if l.status == "not-subject"), key=lambda l: l.lead_id)


def rejected_lines(case, limit: int = 80) -> list[str]:
    from identity import rejection_reason
    out = []
    for l in rejected(case)[:limit]:
        out.append(f"- `{l.lead_id}` **{NAMESAKE_LABEL}** — {l.summary[:180]} "
                   f"{('<' + l.source_url + '>') if l.source_url else ''} — reason: {rejection_reason(l.notes) or 'contradiction'}")
    return out or ["_None._"]


def _best_source(case, lead):
    evs = [e for e in case.evidence_for(lead.lead_id) if e.raw_sha256]
    evs.sort(key=lambda e: {"T1": 0, "T2": 1, "T3": 2, "T4": 3}.get(e.tier, 9))
    return evs[0] if evs else None


def _cite(case, lead) -> str:
    ev = _best_source(case, lead)
    url = lead.source_url or (ev.url if ev else "")
    raw = f" · raw `{ev.raw_file}` sha256 `{ev.raw_sha256[:12]}`" if ev else ""
    return f"[{lead.source_tier} · {registered_domain(url) if url else 'no url'}]({url}){raw}"


def _date_of(lead) -> datetime | None:
    for d in find_dates(lead.summary):
        dt = parse_date(d)
        if dt:
            return dt
    return None


def _strong(case, lead) -> bool:
    return any(e.tier in ("T1", "T2") and e.raw_sha256 for e in case.evidence_for(lead.lead_id))


def _chain(case, lead) -> list:
    out, cur, seen = [lead], lead, set()
    while cur.parents and cur.parents[0] in case.leads and cur.lead_id not in seen:
        seen.add(cur.lead_id)
        cur = case.leads[cur.parents[0]]
        out.append(cur)
    return list(reversed(out))


def build(case) -> str:
    leads = sorted(case.leads.values(), key=lambda l: l.lead_id)
    by_status = defaultdict(list)
    for l in leads:
        by_status[l.status].append(l)
    verified = by_status["verified"]
    facts = [l for l in verified if is_fact(l)]
    m = case.meta
    L = [f"# LeadChain report — {m['case_name']}", "",
         f"- Profile: **{m['profile']}** · Subject: **{m['subject']['name']}** ({m['subject'].get('role')})",
         f"- Generated: {now_iso()} · Leads: {len(leads)} · Verified: {len(verified)} · "
         f"Open: {len(by_status['open'])} · Dead: {len(by_status['dead'])} · "
         f"Needs public confirmation: {len(by_status['needs-public-confirm'])} · "
         f"Possible namesakes: {len(by_status['namesake?'])} · "
         f"Rejected namesakes (not the subject): {len(by_status['not-subject'])}",
         "- Verification rule: a fetched T1 (court/government) or T2 (established news) source, or two independent "
         "T3 sources. Raw page text for every source is in `raw/` with its SHA-256 and fetch time.",
         "- Identity rule (crime profile): a source counts only if it names the subject in full AND at least two "
         "strong anchors agree (exact date of birth, exact age at the source's date, the case's city / county / "
         "court, case number or judge, custody facility, known sentence, employer). Name plus one anchor is listed "
         "under \"Possible namesakes (not this person)\" and never verified. A hard contradiction (another date of "
         "birth or state, federal vs state custody, released vs life sentence) rejects the source: it is kept under "
         "\"Namesakes – not the subject\" with the reason.",
         "- Personal phone numbers, emails, home addresses and protected names (minors, relatives) are redacted.", ""]
    import discover
    gone = discover.unavailable_note(case)
    if gone:
        L += ["> **Sources unavailable during this run** (rate-limited or bot-challenged after backing off; "
              "their results are missing):"] + [f"> - {g}" for g in gone] + [""]
    if m.get("protected"):
        L += ["> Protected people on this case (no footprint, T1/T2 coverage only): " +
              ", ".join(sorted({p.get('redact_as') or p['role'] for p in m['protected']})), ""]

    # channel-safe
    safe = [l for l in facts if _strong(case, l)]
    L += ["## Channel-safe facts (verified, T1/T2 sources only)", ""]
    if safe:
        for l in sorted(safe, key=lambda x: (_date_of(x) or datetime.max, x.lead_id)):
            L.append(f"- {l.summary} — {_cite(case, l)} (`{l.lead_id}`)")
    else:
        L.append("_No verified T1/T2 facts yet._")
    L.append("")

    # timeline
    L += ["## Timeline of verified facts", ""]
    dated = sorted([(d, l) for l in facts if (d := _date_of(l))], key=lambda x: x[0])
    for d, l in dated:
        L.append(f"- **{d:%Y-%m-%d}** — {l.summary} ({_cite(case, l)})")
    if not dated:
        L.append("_No dated verified facts yet._")
    undated = [l for l in facts if not _date_of(l)]
    if undated:
        L += ["", "Undated verified facts:"] + [f"- {l.summary} ({_cite(case, l)})" for l in undated]
    L.append("")

    # chains
    L += ["## Verified chains", "", "Each line follows a verified lead back to the case root.", ""]
    for l in verified[:60]:
        chain = _chain(case, l)
        L.append("- " + " → ".join(f"`{c.lead_id}` {c.type}" for c in chain) + f": {l.summary[:140]}")
    L.append("")

    L += ["## Open leads", ""]
    for l in sorted(by_status["open"] + by_status["expanding"], key=lambda x: (-float(x.confidence), x.lead_id))[:80]:
        L.append(f"- `{l.lead_id}` {l.type} · {l.source_tier} · conf {float(l.confidence):.2f} — "
                 f"{l.summary[:160]} {('<' + l.source_url + '>') if l.source_url else ''}")
    L += ["", "## Possible namesakes (not this person)", "",
          "These sources name someone called the same as the subject but agree on nothing else (no date of birth, "
          "age, location or case number). Do not use them.", ""]
    for l in namesakes(case)[:80]:
        why = re.search(r"identity[= ]namesake\?\s*(\([^)]*\))?", l.notes)
        L.append(f"- `{l.lead_id}` {l.type} · {l.source_tier} — {l.summary[:160]} "
                 f"{('<' + l.source_url + '>') if l.source_url else ''}{(' ' + why.group(1)) if why and why.group(1) else ''}")
    if not by_status["namesake?"]:
        L.append("_None._")
    L += ["", "## Namesakes – not the subject (rejected)", "",
          "Same name, but a hard contradiction shows this is a different person. Kept for the record; never counted.", ""]
    L += rejected_lines(case)
    L += ["", "## Blocked or paywalled – retry", "",
          "The page exists but refused this client (HTTP 402/403/406/429), or could not be reached; the browser-like "
          "retry and archive.org found no copy. Not a dead end: run again later or open by hand.", ""]
    blocked = [l for l in leads if l.status != "dead" and re.search(r"blocked/paywalled – retry|unreachable – retry", l.notes)]
    L += [f"- `{l.lead_id}` {l.summary[:140]} <{l.source_url}> — {l.notes.split('|')[-1].strip()[:120]}"
          for l in blocked] or ["_None._"]
    L += ["", "## Dead ends", ""]
    for l in by_status["dead"][:80]:
        L.append(f"- `{l.lead_id}` {l.summary[:140]} — {l.notes[-80:]}")
    L += ["", "## Needs public confirmation", "",
          "T4 (forum / dark-web) leads and anything else that must be confirmed by a public T1/T2 source "
          "before use.", ""]
    for l in by_status["needs-public-confirm"]:
        L.append(f"- `{l.lead_id}` {l.summary[:160]} <{l.source_url}>")
    if not by_status["needs-public-confirm"]:
        L.append("_None._")
    L += ["", "## Media and licences", ""]
    media = [l for l in leads if l.type == "media"]
    for l in media:
        lic = re.search(r"license=([^;|]+)", l.notes)
        L.append(f"- `{l.lead_id}` {l.summary[:140]} — **licence: {lic.group(1).strip() if lic else 'unknown — do not publish'}** <{l.source_url}>")
    if not media:
        L.append("_No media items._")
    L += ["", "## Sources by tier", ""]
    tiers = defaultdict(set)
    for e in case.evidence:
        if e.raw_sha256:
            tiers[e.tier].add(registered_domain(e.url) if "web.archive.org" not in e.url else "web.archive.org (archived copies)")
    for t in ("T1", "T2", "T3", "T4"):
        L.append(f"- **{t}**: {', '.join(sorted(tiers[t])) or '—'}")
    L += ["", "## Files", "", "- `leads.csv`, `evidence.csv`, `graph.html`, `raw/` (page text + `requests.log`), `jobs/`", ""]
    return "\n".join(L)


def write(case):
    return safe_write(case.dir / "report.md", case.redact_output(build(case)))


# ---------------------------------------------------------------- sales prospect
ROLE_RE = re.compile(r"(?i)\b(co-?owner|owner|co-?founder|founder|managing director|ceo|chief executive|"
                     r"general manager|director|partner|head of [a-z]+)\b")


def build_prospect(case) -> str:
    m = case.meta
    biz = m.get("business", {})
    person = m["subject"]["name"]
    leads = sorted(case.leads.values(), key=lambda l: l.lead_id)
    role_claims = [l for l in leads if l.type == "claim" and person.split()[-1].lower() in l.summary.lower()
                   and ROLE_RE.search(l.summary)]
    role_claims.sort(key=lambda l: (l.status != "verified", {"T1": 0, "T2": 1, "T3": 2}.get(l.source_tier, 3)))
    accounts = [l for l in leads if l.type == "account"]
    site_docs = [l for l in leads if l.type == "document" and biz.get("domain")
                 and registered_domain(l.source_url) == registered_domain(biz["domain"]) and l.status != "dead"]
    news = [l for l in leads if l.type in ("mention", "document") and l.source_tier in ("T2",) and l.status != "dead"]
    posts = [l for l in leads if l.type in ("post",) or (l in site_docs and re.search(r"(?i)journal|blog|news|press", l.source_url))]
    facts = [l for l in leads if l.type == "claim" and l.status == "verified"]
    L = [f"# Prospect — {biz.get('name') or m['case_name']}", "",
         f"_Business identity only. Generated {now_iso()} by LeadChain (sales-prospect profile). "
         f"No personal contact data, home details or family information is collected._", "",
         "## Company", "",
         f"- **Name:** {biz.get('name')}",
         f"- **Website:** https://{biz.get('domain')}/" if biz.get("domain") else "- **Website:** unknown",
         f"- **Search area (input, not a finding):** {m['subject'].get('location') or 'none given'}", ""]
    L += ["## Decision-maker", "", f"- **Name:** {person}"]
    if role_claims:
        r = ROLE_RE.search(role_claims[0].summary).group(0)
        L.append(f"- **Role:** {r} ({role_claims[0].status}, {_cite(case, role_claims[0])})")
        for l in role_claims[:4]:
            L.append(f"  - \"{l.summary[:220]}\" — {_cite(case, l)} · {l.status}")
    else:
        L.append(f"- **Role:** {m['subject'].get('role') or 'not confirmed by a public source yet'}")
    L += ["", "## Public social accounts (company)", ""]
    for a in accounts:
        sig = [e for e in case.evidence_for(a.lead_id) if e.kind == "signal"]
        L.append(f"- {a.summary.split(':')[0]}: <{a.source_url}> — {a.status}"
                 f"{' · linked from official website' if sig else ''}")
    if not accounts:
        L.append("_None found._")
    L += ["", "## Recent public posts and news about their work", ""]
    for l in (posts + news)[:20]:
        L.append(f"- {l.summary[:160]} <{l.source_url}> ({l.source_tier})")
    if not (posts or news):
        L.append("_None found._")
    L += ["", "## Verified business facts", ""]
    for l in facts[:25]:
        L.append(f"- {l.summary[:240]} — {_cite(case, l)}")
    if not facts:
        L.append("_None verified yet._")
    contacts = sorted({e for l in site_docs for e in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", l.notes + l.summary)})
    L += ["", "## Public business contact routes", "",
          "- Website contact page (see leads graph)" + (f"; role emails seen: {', '.join(contacts)}" if contacts else ""),
          "", "## Limits", "",
          "- Instagram, Facebook and LinkedIn profile content needs a login, so it is not fetched; only the account URLs linked from the official website are listed.",
          f"- Full lead chain: `cases/{case.slug}/leads.csv` and `graph.html`.", ""]
    return "\n".join(L)


def write_prospect(case):
    if case.profile != "sales-prospect":
        raise ValueError("prospect.md is only for the sales-prospect profile")
    return safe_write(case.dir / "prospect.md", case.redact_output(build_prospect(case)))
