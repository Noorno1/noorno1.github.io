"""Fetch one page (directly, or via its Wayback copy) and turn it into leads.

The claim text stored in a lead is the redacted sentence exactly as it appears
in the source, so it can be matched against the raw file. The LLM only decides
whether a sentence is about the subject and writes the document's one-line
summary.
"""
from __future__ import annotations

import re

from extract import claims_from_text, corroborates, social_links
from guardrails import GuardrailError
from net import FetchRefused, Fetcher, Response
from sources import wayback_closest
from tiers import registered_domain, tier_of


def fetch_with_archive(f: Fetcher, url: str, purpose: str = "") -> tuple[Response | None, str]:
    """Return (response, how). Falls back to the Wayback copy when the live page
    is unreachable, refused by robots, paywalled or gone."""
    try:
        r = f.get(url, purpose=purpose)
        if r.status < 400 and len(r.text) > 400:
            return r, "live"
    except GuardrailError:
        raise
    except (FetchRefused, OSError) as e:
        f.log("NOTE", url, "FALLBACK", 0, "", f"live fetch failed ({type(e).__name__}); trying Wayback")
    for snap in wayback_closest(f, url):
        try:
            r = f.get(snap["url"], purpose=f"wayback copy of {url}")
            if r.status < 400 and len(r.text) > 400:
                r.meta["archived_from"] = url
                r.meta["archived_at"] = snap["timestamp"]
                return r, "wayback"
        except (FetchRefused, OSError):
            pass
    return None, "unreachable"


def subject_names(case) -> list[str]:
    s = case.subject
    names = [s["name"]] + s.get("aliases", [])
    biz = (case.meta.get("business") or {}).get("name")
    if biz:
        names.append(biz)
    return [n for n in names if n]


def ingest_url(case, f: Fetcher, llm, url: str, parent_id: str, found_by: str,
               max_claims: int = 8, lead_type: str = "document", title_hint: str = "",
               into=None) -> dict:
    """Fetch url and add claim leads under a document lead. If `into` (an existing
    lead for this URL) is given it becomes the document; otherwise a new document
    lead is created under parent_id. Returns stats dict."""
    stats = {"claims": 0, "doc": None, "how": ""}
    existing = into or case.find(source_url=url, type_=lead_type)
    if existing and [e for e in case.evidence_for(existing.lead_id) if e.kind == "source"]:
        stats["doc"] = existing
        stats["how"] = "already"
        return stats
    r, how = fetch_with_archive(f, url, purpose=found_by)
    stats["how"] = how
    parent = case.leads[parent_id]
    if r is None:
        doc = into or case.add_lead(lead_type, f"Unreachable source: {title_hint or url}", [parent_id],
                                    source_url=url, found_by=found_by, confidence=0.1)
        doc.notes = (doc.notes + " | " if doc.notes else "") + "live and archived fetch failed"
        doc.status = "dead"
        stats["doc"] = doc
        return stats
    names = subject_names(case)
    title = r.title or title_hint or url
    rel, score, reason = llm.judge(" | ".join(names), case.meta.get("case_name", ""), (title + "\n" + r.text)[:4000])
    summary = f"{title[:160]}"
    if rel and llm.enabled:
        summary = f"{title[:120]} — {llm.summarise(r.text[:5000], 30)}"
    note = f"fetched via {how}; relevance={score} ({reason})"
    if into is not None:
        doc = into
        doc.notes = (doc.notes + " | " if doc.notes else "") + note + f"; title: {case.clean(title[:150])}"
        doc.confidence = max(float(doc.confidence), score)
    else:
        doc = case.add_lead(lead_type, summary, [parent_id], source_url=url, found_by=found_by,
                            confidence=max(0.2, score), notes=note)
    ev = case.add_evidence(doc.lead_id, r.url if how == "wayback" else url, "source", r.raw, quote=title)
    if how == "wayback":
        # the archived copy carries the tier of the original publisher
        ev.tier = tier_of(url)
    stats["doc"] = doc
    ident = None
    if case.profile == "crime" and (__import__("store").is_auto(found_by) or __import__("store").is_auto(doc.found_by)):
        import identity
        ident, why = identity.page_verdict(identity.subject_identifiers(case), r.raw.get("main") or r.raw.get("text", ""), url)
        if not identity.parse_note(doc.notes):
            doc.notes += "; " + identity.note(ident, why)
    if not rel:
        doc.status = "dead"
        doc.notes += " | not about the subject"
        return stats
    for sent, sc in claims_from_text(r.raw.get("main") or r.raw.get("text", r.text), names, limit=max_claims * 2):
        if stats["claims"] >= max_claims:
            break
        ok, s2, why = llm.judge(" | ".join(names), case.meta.get("case_name", ""), sent) if llm.enabled else (True, 0.6, "")
        if not ok:
            continue
        claim = case.add_lead("claim", sent, [doc.lead_id], source_url=url, found_by=found_by,
                              confidence=min(0.95, 0.4 + 0.1 * sc), notes=f"quote from {registered_domain(url)}")
        ev = case.add_evidence(claim.lead_id, r.url if how == "wayback" else url, "source", r.raw, quote=sent)
        if how == "wayback":
            ev.tier = tier_of(url)
        stats["claims"] += 1
    # social / profile links are new leads (accounts) — stay open until a second signal
    # crime profile: only a page that is identity-matched to the subject may link accounts to them
    # (a namesake's page, or a site's own boilerplate links, must not become the subject's accounts)
    if ident not in (None, "matched"):
        return stats
    if case.profile != "sales-prospect" or registered_domain(url) in case.business_domains():
        for label, link in social_links(r.links).items():
            acc = case.add_lead("account", f"{label} link found on {registered_domain(url)}: {link}",
                                [doc.lead_id], source_url=link, found_by=f"{found_by}:links", confidence=0.3)
            case.add_evidence(acc.lead_id, url, "signal", r.raw, quote=f"cross-link from {url}")
    return stats


def corroborate_all(case) -> int:
    """Cross-check claims against every other stored raw page (plain string matching).
    Adds corroboration evidence when another independent source contains the same facts."""
    texts = {}
    excluded = {e.raw_file for e in case.evidence
                if e.lead_id in case.leads and case.leads[e.lead_id].status in ("namesake?", "dead")
                and case.leads[e.lead_id].type in ("document", "mention")}
    for e in case.evidence:
        if e.raw_file and e.raw_sha256 and e.raw_file not in texts and e.raw_file not in excluded:
            p = case.dir / e.raw_file
            if p.exists():
                texts[e.raw_file] = (e.url, e.tier, e.raw_sha256, e.fetched_at,
                                     p.read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1])
    added = 0
    for lead in list(case.leads.values()):
        if lead.type != "claim" or lead.status in ("verified", "dead"):
            continue
        own = registered_domain(lead.source_url) if lead.source_url else ""
        for raw_file, (url, tier, sha, ts, text) in texts.items():
            if registered_domain(url) == own or "web.archive.org" in url and own in url:
                continue
            if corroborates(lead.summary, text):
                original = url
                m = re.search(r"/web/\d+[a-z_]*/(https?://.+)$", url)
                if m:
                    original = m.group(1)
                    if registered_domain(original) == own:
                        continue
                ev = case.add_evidence(lead.lead_id, url, "corroboration",
                                       {"raw_file": raw_file, "sha256": sha, "fetched_at": ts},
                                       quote="same facts found in independent source")
                ev.tier = tier_of(original)
                added += 1
    return added
