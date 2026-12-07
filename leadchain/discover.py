"""Discovery for known cases: seeds that do not depend on a web search engine.

* Wikipedia seed: articles found by title (the subject's names and the case
  name, following disambiguation pages), kept only when identity-MATCHED
  (full name + date of birth / age / location / case number). The article's
  cited references become leads, and its Wikidata item (QID) is taken from the
  matched article itself, never from a name search, so a namesake's item
  cannot slip in.
* News without DuckDuckGo: when DuckDuckGo is unavailable (HTTP 202 bot
  challenge), sources.news_fallback() covers GDELT (with a date window),
  Google News RSS for name + location, and Wayback CDX over national and
  in-state news sites.
* US state awareness: the department of corrections offender search and the
  state court portal for the subject's state, as check-by-hand links unless a
  public endpoint can be searched automatically. VINELink covers every state,
  and custody can be in another state (inmates are moved).
* Sources that stay rate-limited are reported as unavailable.
"""
from __future__ import annotations

import base64
import re
import urllib.parse

import identity
from guardrails import GuardrailError, check_url
from ingest import ingest_url, subject_names
from sources import ddg_available, news_fallback, wiki_seed
from tiers import registered_domain, tier_of

# Department of corrections offender searches (search forms: links only; terms usually forbid automation)
STATE_DOC = {
    "CO": ("Colorado Department of Corrections — offender search", "https://www.doc.state.co.us/oss/"),
    "WI": ("Wisconsin Department of Corrections — offender locator", "https://appsdoc.wi.gov/lop/"),
    "TX": ("Texas Department of Criminal Justice — inmate search", "https://inmate.tdcj.texas.gov/InmateSearch/start.action"),
    "CA": ("California CDCR — inmate locator", "https://inmatelocator.cdcr.ca.gov/"),
    "FL": ("Florida Department of Corrections — offender search", "https://pubapps.fdc.myflorida.com/OffenderSearch/search.aspx"),
    "NY": ("New York DOCCS — incarcerated lookup", "https://nysdoccslookup.doccs.ny.gov/"),
    "PA": ("Pennsylvania DOC — inmate locator", "https://inmatelocator.cor.pa.gov/"),
    "MI": ("Michigan DOC — offender tracking (OTIS)", "https://mdocweb.state.mi.us/otis2/otis2.aspx"),
    "ID": ("Idaho Department of Correction — resident/client search", "https://www.idoc.idaho.gov/resident-client-search/"),
}
# A state DOC person page (not the search form), by the department's own number, where the address pattern is public.
# Fetched only when a matched source states the number; it counts only if the page itself matches two anchors.
DOC_DETAIL = {
    "FL": ("Florida Department of Corrections — offender detail (DC number {num})",
           "https://pubapps.fdc.myflorida.com/OffenderSearch/detail.aspx?Page=Detail&DCNumber={num}&TypeSearch=AI"),
    "ID": ("Idaho Department of Correction — resident/client detail (IDOC number {num})",
           "https://www.idoc.idaho.gov/content/prisons/resident-client-search/details/{num}"),
}
# which department a stated number belongs to ("DC number 123456" is Florida's; "IDOC #123456" Idaho's)
DOC_NUMBER_STATE = {"FDC": "FL", "DC": "FL", "IDOC": "ID", "CDOC": "CO", "TDCJ": "TX", "CDCR": "CA", "WDOC": "WI"}
# a DOC person page, not a search form or result list: an address with the person's number in it
DOC_DETAIL_RE = re.compile(r"(?i)(?:detail|details|offender|inmate|resident)[^?#]*(?:[/=]\d{4,8}\b)|[?&](?:DCNumber|"
                           r"doc_?num(?:ber)?|offender_?id|inmate_?id|id)=[A-Z]?\d{4,8}\b")
DOC_FORM_RE = re.compile(r"(?i)(?:search|locator|lookup|results)(?:\.aspx|\.action|/?$|\?(?!.*\b(?:DCNumber|id)=))")
STATE_COURTS = {
    "CO": ("Colorado Judicial Branch — court records (search by hand; no free statewide name search)",
           "https://www.coloradojudicial.gov/"),
    "TX": ("Texas re:SearchTX", "https://research.txcourts.gov/"),
    "CA": ("California Courts — find your court", "https://www.courts.ca.gov/find-my-court.htm"),
    "FL": ("Florida courts — clerk lookup", "https://www.flclerks.com/page/CountyClerks"),
    "NY": ("New York WebCrims / eCourts", "https://iapps.courts.state.ny.us/webcrim_attorney/"),
    "AZ": ("Arizona public access", "https://apps.supremecourt.az.gov/publicaccess/"),
    "PA": ("Pennsylvania UJS portal", "https://ujsportal.pacourts.us/CaseSearch"),
    "WI": ("Wisconsin Circuit Court Access (WCCA)", "https://wcca.wicourts.gov/"),
}
VINELINK = ("VINELink — custody status in any US state (search by hand)", "https://vinelink.vineapps.com/")


def _accept(case, llm):
    ids = identity.subject_identifiers(case)

    def ok(page) -> bool:
        if case.profile == "crime":
            text = page.get("main") or page.get("text", "")
            return identity.page_verdict(ids, text, page["url"])[0] == "matched"
        rel, _, _ = llm.judge(" | ".join(subject_names(case)), case.meta.get("case_name", ""), page["text"][:4000])
        return rel
    return ok


def wikipedia(case, f, llm, parent_id: str, found_by: str = "wikipedia", max_refs: int = 40,
              names: list[str] | None = None) -> dict:
    """Seed from Wikipedia. Returns {'pages': [doc leads], 'refs': [ref leads], 'qids': [...]}."""
    from intl import country
    c = country(case.subject.get("country"))
    langs = ["en"] + [l for l in (c["wiki"] if c else []) if l != "en"][:1]
    names = names or subject_names(case)
    out = {"pages": [], "refs": [], "qids": []}
    for lang in langs:
        for page in wiki_seed(f, names, case.meta.get("case_name", "") if case.profile == "crime" else "",
                              lang=lang, accept=_accept(case, llm), max_pages=3):
            st = ingest_url(case, f, llm, page["url"], parent_id, found_by, max_claims=12, lead_type="document",
                            title_hint=page["title"])
            doc = st["doc"]
            if doc is None or doc.status == "dead":
                continue
            out["pages"].append(doc)
            if page.get("qid") and page["qid"] not in out["qids"]:
                out["qids"].append(page["qid"])
                case.add_lead("document", f"Wikidata {page['qid']} (linked from the matched Wikipedia article "
                              f"'{page['title']}')", [doc.lead_id], source_url=f"https://www.wikidata.org/wiki/{page['qid']}",
                              found_by="wikidata", confidence=0.6,
                              notes="identity=matched (taken from the identity-matched Wikipedia article); anchor=wikipedia")
            for ref in page["refs"]:
                if len(out["refs"]) >= max_refs:
                    break
                if re.search(r"(?i)archive\.org/web|isbn|doi\.org|worldcat|google\.com/books|amazon\.|"
                             r"wikipedia|wikimedia|wikidata", ref):
                    continue
                try:
                    check_url(ref)
                except GuardrailError:
                    continue
                if case.find(source_url=ref):
                    continue
                t = "document" if tier_of(ref) == "T1" else "mention"
                out["refs"].append(case.add_lead(t, f"Cited in Wikipedia '{page['title']}': {ref}", [doc.lead_id],
                                                 source_url=ref, found_by=f"{found_by}:ref", confidence=0.45))
    return out


def decode_gnews(url: str) -> str:
    """Google News RSS links wrap the article URL; older links carry it base64-encoded. '' if it cannot be read."""
    m = re.search(r"news\.google\.com/(?:rss/)?articles/([A-Za-z0-9_-]+)", url or "")
    if not m:
        return url
    s = m.group(1)
    try:
        raw = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except (ValueError, TypeError):
        return ""
    u = re.search(rb"https?://[\x21-\x7e]+", raw)
    if not u:
        return ""
    return u.group(0).decode("ascii", errors="ignore").rstrip("\x01\xd2")


def news(case, f, parent_id: str, found_by: str = "news", force: bool = False) -> list[dict]:
    """News hits without DuckDuckGo. Used when DuckDuckGo is unavailable, or always with force=True.
    Returns hits (url, title, via, date); Google News items that cannot be resolved become T3 mentions."""
    if ddg_available(f) and not force:
        return []
    s = case.subject
    hits = []
    for h in news_fallback(f, subject_names(case), s.get("location", ""), identity.state_of(s.get("location", "")),
                           cc=s.get("country") or "US"):
        if h["via"] == "google-news":
            real = decode_gnews(h["url"])
            if not real:
                case.add_lead("mention", f"{h['title']} ({h.get('source', 'news')}, {h['date'][:16]}) — Google News item; "
                              f"open by hand", [parent_id], source_url=h["url"], found_by=f"{found_by}:google-news",
                              confidence=0.2, notes="link could not be resolved without a browser")
                continue
            h = {**h, "url": real}
        hits.append({**h, "via": f"{found_by}:{h['via']}"})
    return hits


def state_links(case, parent_id: str) -> list:
    """Department of corrections, state courts and VINELink for the subject's US state (check by hand)."""
    if case.profile != "crime":
        return []
    st = identity.state_of(case.subject.get("location", ""))
    cc = case.subject.get("country") or ""
    if not st and cc not in ("", "US"):
        return []
    out = []
    name = case.subject["name"]
    for table, what in ((STATE_DOC, "corrections"), (STATE_COURTS, "courts")):
        if st and st in table:
            label, url = table[st]
            if not case.find(source_url=url):
                out.append(case.add_lead("document", f"Check by hand ({what}, {st}): {label} — search '{name}'",
                                         [parent_id], source_url=url, found_by="records:links", confidence=0.2,
                                         notes="links only — the search form's terms do not allow automated queries"))
    if st and st not in STATE_DOC:
        q = urllib.parse.quote(f"{identity.CODE_TO_STATE[st].title()} department of corrections offender search")
        out.append(case.add_lead("document", f"Check by hand (corrections, {st}): find the state's offender search",
                                 [parent_id], source_url=f"https://duckduckgo.com/?q={q}", found_by="records:links",
                                 confidence=0.1, notes="links only"))
    if (st or cc == "US") and not case.find(source_url=VINELINK[1]):
        out.append(case.add_lead("document", f"Check by hand: {VINELINK[0]} — search '{name}'. Custody can be in "
                                 f"another state.", [parent_id], source_url=VINELINK[1], found_by="records:links",
                                 confidence=0.1, notes="links only"))
    return out


def custody_links(case, parent_id: str) -> list:
    """State DOC lookup for the state the subject is HELD in (inmates are moved: Colorado to Wisconsin), from the
    case facts. The step is recorded in case.meta['steps'] so the report can say whether it was done."""
    if case.profile != "crime":
        return []
    ids = identity.subject_identifiers(case)
    steps = case.meta.setdefault("steps", {})
    states = [x for x in dict.fromkeys([ids.get("custody_state"), ids.get("state")]) if x]
    steps["doc_lookup"] = states
    out = []
    name = case.subject["name"]
    fac = (ids.get("facilities") or [""])[0].title()
    for st in states:
        if st in STATE_DOC:
            label, url = STATE_DOC[st]
        else:
            q = urllib.parse.quote(f"{identity.CODE_TO_STATE[st].title()} department of corrections offender search")
            label, url = f"{identity.CODE_TO_STATE[st].title()} department of corrections (find its offender search)", \
                f"https://duckduckgo.com/?q={q}"
        if case.find(source_url=url):
            continue
        # U4 (retest 6): the title says what the page is (a search form) and why this state; it never names the
        # facility or says the subject is listed: that is only known once a detail page is read
        why = ("custody state named by matched sources" if st == ids.get("custody_state")
               else "the subject's home state")
        out.append(case.add_lead("document", f"Check by hand (corrections, {st}): {label} — search form, search "
                                             f"'{name}'; why this state: {why}",
                                 [parent_id], source_url=url, found_by="records:links", confidence=0.2,
                                 notes="state DOC lookup step; links only — the search form's terms do not allow "
                                       "automated queries"))
    return out


def court_docket(case, parent_id: str) -> list:
    """Court-docket step: the state court portal(s) for the case (search by name + year) and the case number if a
    matched source stated it. Recorded in case.meta['steps']['court_docket']."""
    if case.profile != "crime":
        return []
    ids = identity.subject_identifiers(case)
    st = ids.get("state")
    out = []
    if st and st in STATE_COURTS:
        label, url = STATE_COURTS[st]
        if not case.find(source_url=url):
            out.append(case.add_lead("document", f"Check by hand (court docket, {st}): {label} — search "
                                     f"'{case.subject['name']}' and the case year", [parent_id], source_url=url,
                                     found_by="records:links", confidence=0.2,
                                     notes="court docket step; links only"))
    if ids.get("case_numbers"):  # a case search by name and year finds the number; with it, read the docket by hand
        for num in ids["case_numbers"][:2]:
            year = (identity.case_key(num) or ("",))[0]
            q = f"'{case.subject['name']}' {('20' + year) if year else ''}".strip()
            label = f"Court docket for case {num}: search {q} or the case number at the state court portal"
            if st and st in STATE_COURTS and not case.find(summary=case.clean(f"Check by hand: {label}")):
                out.append(case.add_lead("document", f"Check by hand: {label}", [parent_id],
                                         source_url=STATE_COURTS[st][1] + f"#case-{num}", found_by="records:links",
                                         confidence=0.2, notes="court docket step; case number known; links only"))
    prev = (case.meta.get("steps") or {}).get("court_docket") or {}
    case.meta.setdefault("steps", {})["court_docket"] = {**prev, "state": st or "",
                                                         "case_numbers": ids.get("case_numbers", []),
                                                         "name_year_search": f"{case.subject['name']} + case year"}
    return out


def completeness(case) -> list[str]:
    """What is still missing before a crime case can be called done: case number, court docket, custody (DOC)."""
    if case.profile != "crime":
        return []
    ids = identity.subject_identifiers(case)
    steps = case.meta.get("steps") or {}
    missing = []
    if not ids.get("case_numbers"):
        missing.append("no case number found: search the court docket by name + year")
    if "court_docket" not in steps:
        missing.append("court-docket step not run")
    if "doc_lookup" not in steps:
        missing.append("state DOC (custody) lookup step not run")
    elif not ids.get("facilities") and not ids.get("custody_state"):
        missing.append("custody not established: check the state DOC links (inmates can be held in another state)")
    return missing


def corroborate_cited(case) -> int:
    """An identity-matched Wikipedia article is corroborated by a cited reference that was itself fetched,
    identity-matched and verified from a T1/T2 source."""
    added = 0
    for doc in list(case.leads.values()):
        if not doc.found_by.startswith(("wikipedia", "record:wikipedia")) or doc.type != "document" \
                or doc.status == "verified" or identity.parse_note(doc.notes) != "matched":
            continue
        for ref in case.children(doc.lead_id):
            if ref.status != "verified" or tier_of(ref.source_url) not in ("T1", "T2") \
                    or case.identity_of(ref) not in ("matched", None):
                continue
            src = next((e for e in case.evidence_for(ref.lead_id) if e.raw_sha256 and e.kind == "source"), None)
            if src is None or registered_domain(src.url) == registered_domain(doc.source_url):
                continue
            ev = case.add_evidence(doc.lead_id, src.url, "corroboration",
                                   {"raw_file": src.raw_file, "sha256": src.raw_sha256, "fetched_at": src.fetched_at},
                                   quote=f"cited reference {ref.lead_id}, fetched and identity-matched")
            ev.tier = tier_of(ref.source_url)
            added += 1
            break
    return added


def unavailable_note(case) -> list[str]:
    """Human-readable lines for sources that stayed rate-limited or challenged during the last runs."""
    out = []
    for host, e in sorted((case.meta.get("unavailable_sources") or {}).items()):
        out.append(f"{host}: unavailable (HTTP {e.get('status')}, {e.get('at', '')[:16]}) — {e.get('note', '')}. "
                   f"Results from this source are missing; run again later.")
    return out
