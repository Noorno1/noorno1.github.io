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


# 402 Payment Required, 403 Forbidden, 406 Not Acceptable, 429 Too Many Requests, 451: the page exists but this
# client was refused (paywall, bot wall, rate limit). Retry, never "dead". Only 404 / 410 mean the page is gone.
BLOCKED_STATUS = {401, 402, 403, 406, 429, 451}
GONE_STATUS = {404, 410}
BROWSER_HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                                 "Chrome/124.0 Safari/537.36",
                   "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                   "Accept-Language": "en-US,en;q=0.9"}
BLOCKED_NOTE = "blocked/paywalled – retry"


def fetch_with_archive(f: Fetcher, url: str, purpose: str = "", archived: str = "",
                       live_ok: bool = True) -> tuple[Response | None, str]:
    """Return (response, how): how is 'live', 'wayback', 'blocked' (402/403/406/429: refused, the page exists),
    'gone' (404/410) or 'unreachable' (network error, robots.txt, server error).

    A refused or near-empty live page is retried once with a browser-like User-Agent (robots.txt is still
    obeyed), then the Wayback Machine copy is tried. archived: a known Wayback copy (the `id_` raw file) tried
    before any other copy. live_ok=False: the original is never fetched live (its robots.txt disallows us)."""
    live = None
    short = None  # an HTTP 200 page whose text came out short: never "blocked", never "dead"
    if archived:
        try:
            r = f.get(archived, purpose=f"wayback copy of {url}")
            if r.status < 400 and _enough(r):
                r.meta["archived_from"] = url
                r.meta["archived_at"] = (re.search(r"/web/(\d+)", archived) or [None, ""])[1]
                return r, "wayback"
            if r.status < 400:
                short = r
        except (FetchRefused, OSError):
            pass
    try:
        if not live_ok:
            raise FetchRefused("live fetch not allowed (robots.txt): archived copy only")
        r = f.get(url, purpose=purpose)
        live = r.status
        if r.status < 400 and _enough(r):
            return r, "live"
        if r.status < 400:
            short = r
        if r.status in BLOCKED_STATUS or r.status < 400:  # refused, or a stub (paywall / consent wall)
            try:
                r2 = f.get(url, purpose=f"{purpose} (retry with a browser-like user agent)", headers=BROWSER_HEADERS,
                           retries=0)
                if r2.status < 400 and _enough(r2):
                    return r2, "live"
                if r2.status < 400 and (short is None or len(r2.text) > len(short.text)):
                    short = r2
            except (FetchRefused, OSError):
                pass
    except GuardrailError:
        raise
    except (FetchRefused, OSError) as e:
        f.log("NOTE", url, "FALLBACK", 0, "", f"live fetch failed ({type(e).__name__}); trying Wayback")
    for snap in wayback_closest(f, url):
        try:
            r = f.get(snap["url"], purpose=f"wayback copy of {url}")
            if r.status < 400 and not _enough(r) and short is None:
                short = r
            if r.status < 400 and _enough(r):
                r.meta["archived_from"] = url
                r.meta["archived_at"] = snap["timestamp"]
                return r, "wayback"
        except (FetchRefused, OSError):
            pass
    if short is not None:  # HTTP 200, no better copy: keep it, say the extractor returned (almost) no text
        short.meta["extract_note"] = (f"extractor returned no text (HTTP 200, {len(short.text)} chars; "
                                      f"{short.meta.get('_extract', 'filtered')})")
        f.log("NOTE", url, 200, 0, "", short.meta["extract_note"])
        return short, "live-short"
    if live in GONE_STATUS:
        return None, "gone"
    if live is not None and live in BLOCKED_STATUS:
        f.last_blocked_status = live
        return None, "blocked"
    return None, "unreachable"


def _enough(r) -> bool:
    """Enough page text to work with: the extractor's text or the main-article text (trafilatura)."""
    if (r.meta or {}).get("file_type") == "pdf":  # a court filing can be one short page
        return len(r.text.strip()) > 100
    return len(r.text) > 400 or len((r.raw or {}).get("main") or "") > 400


def subject_names(case) -> list[str]:
    s = case.subject
    names = [s["name"]] + s.get("aliases", [])
    biz = (case.meta.get("business") or {}).get("name")
    if biz:
        names.append(biz)
    return [n for n in names if n]


def ingest_url(case, f: Fetcher, llm, url: str, parent_id: str, found_by: str,
               max_claims: int = 8, lead_type: str = "document", title_hint: str = "",
               into=None, archived: str = "", live_ok: bool = True, gate=None, prefetched=None) -> dict:
    """Fetch url and add claim leads under a document lead. If `into` (an existing
    lead for this URL) is given it becomes the document; otherwise a new document
    lead is created under parent_id. Returns stats dict."""
    stats = {"claims": 0, "doc": None, "how": ""}
    existing = into or case.find(source_url=url, type_=lead_type)
    if existing and [e for e in case.evidence_for(existing.lead_id) if e.kind == "source"]:
        stats["doc"] = existing
        stats["how"] = "already"
        return stats
    if prefetched is not None:  # v2: a page already fetched (a deferred page re-checked later)
        r, how = prefetched
    else:
        r, how = fetch_with_archive(f, url, purpose=found_by, archived=archived, live_ok=live_ok)
    stats["how"] = how
    if gate is not None and r is not None:  # v2 (R7): the noise gate decides before any lead is made
        why = gate(r)
        if why:
            stats.update(dropped=why, response=(r, how))
            return stats
    stats["extract"] = (r.meta or {}).get("_extract", "") if r is not None else ""
    parent = case.leads[parent_id]
    if r is None:
        label = {"gone": "Gone (HTTP 404/410)", "blocked": "Blocked or paywalled (retry)"}.get(how, "Unreachable (retry)")
        doc = into or case.add_lead(lead_type, f"{label}: {title_hint or url}", [parent_id],
                                    source_url=url, found_by=found_by, confidence=0.1)
        if how == "gone":  # only a missing page (404 / 410) with no archived copy is a dead end
            doc.notes = (doc.notes + " | " if doc.notes else "") + "page gone (404/410) and no archived copy"
            doc.status = "dead"
        else:
            st = getattr(f, "last_blocked_status", None) if how == "blocked" else None
            doc.notes = (doc.notes + " | " if doc.notes else "") + (
                f"{BLOCKED_NOTE} (HTTP {st}; browser-like retry and archive.org failed)" if how == "blocked"
                else "unreachable – retry (network error, robots.txt or server error; archive.org failed)")
            if doc.status == "dead":
                doc.status = "open"
        stats["doc"] = doc
        return stats
    names = subject_names(case)
    title = r.title or title_hint or url
    rel, score, reason = llm.judge(" | ".join(names), case.meta.get("case_name", ""), (title + "\n" + r.text)[:4000])
    summary = f"{title[:160]}"
    if rel and llm.enabled:
        summary = f"{title[:120]} — {llm.summarise(r.text[:5000], 30)}"
    note = f"fetched via {how}; relevance={score} ({reason})"
    if r.meta.get("extract_note"):
        note += f"; {r.meta['extract_note']}"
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
    if not rel:  # a page that answered (HTTP 200) is never "dead": only 404/410 are
        doc.notes += " | judged not about the subject (kept open)"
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
                if e.lead_id in case.leads and case.leads[e.lead_id].status in ("not-subject", "dead")
                and case.leads[e.lead_id].type in ("document", "mention")}
    for e in case.evidence:
        if e.raw_file and e.raw_sha256 and e.raw_file not in texts and e.raw_file not in excluded:
            p = case.dir / e.raw_file
            if p.exists():
                texts[e.raw_file] = (e.url, e.tier, e.raw_sha256, e.fetched_at,
                                     p.read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1])
    added = 0
    for lead in list(case.leads.values()):
        if lead.type != "claim" or lead.status in ("verified", "dead", "not-subject"):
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
