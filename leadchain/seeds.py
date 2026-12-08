"""LeadChain v2: where a researcher looks first, as candidate producers.

Every producer is PURE: it takes (case, fetcher, name model, identifiers) and returns Candidates. It never adds
leads or changes the case, so all producers can run in parallel in the bounded discovery phase (R1) and their
order of completion cannot change the result (R5). The read phase then fetches the best candidates first.

Order of expected yield (a human researcher's order):
  1. court opinions and dockets (CourtListener search, the state's appellate hosts once a case number is known)
  2. the subject's Wikipedia article: never cited as the final source, but its references are
  3. state DOC / BOP records (second hop, once the facility, state or DOC number is known)
  4. agency / DA releases and official video (the evidence step)
  5. reputable press, for dates and quotes (credited as press, never as primary)
"""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field

import config
from guardrails import GuardrailError, check_url
from tiers import is_aggregator, tier_of

KIND_BASE = {"court_opinion": 100, "court_doc": 96, "docket": 90, "doc_record": 88, "agency": 80,
             "official_video": 70, "wikipedia": 65, "wiki_ref": 55, "press": 45, "search": 40, "other": 20,
             "aggregator": 2}
TIER_BONUS = {"T1": 20, "T2": 6, "T3": -12, "T4": -40}
TRACKING = re.compile(r"^(?:utm_[a-z]+|fbclid|gclid|mc_cid|mc_eid|ref|cmpid|ocid)$", re.I)
SKIP_REF = re.compile(r"(?i)archive\.org/web|isbn|doi\.org|worldcat|google\.com/books|amazon\.|wikipedia|"
                      r"wikimedia|wikidata|facebook\.com|twitter\.com|x\.com/|instagram\.com|tiktok\.com")


@dataclass
class Candidate:
    url: str
    title: str = ""
    via: str = ""
    kind: str = "other"
    snippet: str = ""
    score: float = 0.0
    meta: dict = field(default_factory=dict)


def canonical(url: str) -> str:
    """One spelling per page: https, lower-case host without www, no fragment, no tracking parameters, no
    trailing slash."""
    try:
        p = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return url
    host = (p.hostname or "").lower()
    if not host:
        return url
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)]
    path = p.path.rstrip("/") or "/"
    scheme = "https" if p.scheme in ("http", "https") else p.scheme
    netloc = host + (f":{p.port}" if p.port and p.port not in (80, 443) else "")
    return urllib.parse.urlunsplit((scheme, netloc, path, urllib.parse.urlencode(q), ""))


def score(c: Candidate, model, ids: dict) -> float:
    """Expected yield: source kind, tier, the subject named in full in the title/snippet, an anchor there."""
    tier = tier_of(c.url)
    s = KIND_BASE.get(c.kind, 20) + TIER_BONUS.get(tier, 0)
    head = f"{c.title} {c.snippet}"
    if model.names_in_full(head):
        s += 15
    elif model.surname_spans(head):
        s -= 10
    from intl import fold
    h = fold(head)
    if any(cn.lower().replace(" ", "") in h.replace(" ", "") for cn in ids.get("case_numbers", [])):
        s += 12
    if any(j in h for j in ids.get("jurisdiction", [])):
        s += 6
    if is_aggregator(c.url):
        s = min(s, KIND_BASE["aggregator"])
    return float(s)


def rank(cands: list[Candidate], model, ids: dict) -> list[Candidate]:
    """Deduplicated (canonical URL, best score kept) and sorted by (-score, url): the same input always gives the
    same order (R5)."""
    best: dict[str, Candidate] = {}
    for c in cands:
        try:
            check_url(c.url)
        except GuardrailError:
            continue
        c.score = score(c, model, ids)
        k = canonical(c.url)
        if k not in best or c.score > best[k].score or (c.score == best[k].score and c.url < best[k].url):
            best[k] = c
    return sorted(best.values(), key=lambda c: (-c.score, canonical(c.url)))


# ---------------------------------------------------------------- producers
def wikipedia(case, f, model, ids) -> list[Candidate]:
    """The subject's article (identity-checked) and the sources it cites."""
    import identity
    import sources
    names = [case.subject["name"]] + list(case.subject.get("aliases", []))

    def accept(page):
        st, _ = identity.page_verdict(ids, page.get("text", ""), page.get("url", ""))
        return st in ("matched", "namesake?") and model.names_in_full(page.get("text", ""))

    out = []
    pages = sources.wiki_seed(f, names, case.meta.get("case_name", "") if case.profile == "crime" else "",
                              accept=accept, max_pages=2)
    for page in pages:
        out.append(Candidate(page["url"], page.get("title", ""), "wikipedia", "wikipedia",
                             meta={"qid": page.get("qid", "")}))
        for ref in page.get("refs", [])[:60]:
            if SKIP_REF.search(ref):
                continue
            out.append(Candidate(ref, "", "wikipedia-ref", "wiki_ref", meta={"cited_by": page["url"]}))
    return out


def wikidata(case, f, model, ids, qids: list[str]) -> dict:
    """Hints from the subject's Wikidata item (linked from the matched article): date of birth, place of
    detention, conviction. Hints steer later lookups; they are never cited as facts."""
    out = {}
    for q in qids[:1]:
        try:
            r = f.get(f"https://www.wikidata.org/wiki/Special:EntityData/{q}.json", purpose="wikidata hints",
                      store=False, retries=0)
            ent = r.json().get("entities", {}).get(q, {}) if r.status < 400 else {}
        except Exception:
            continue
        claims = ent.get("claims", {})

        def first(pid):
            for c in claims.get(pid, []):
                v = (c.get("mainsnak", {}).get("datavalue") or {}).get("value")
                if v:
                    return v
            return None
        dob = first("P569")
        if isinstance(dob, dict) and dob.get("time"):
            out["dob"] = dob["time"].lstrip("+")[:10]
        det = first("P2632")
        if isinstance(det, dict) and det.get("id"):
            out["place_of_detention_qid"] = det["id"]
        conv = first("P1399")
        if isinstance(conv, dict) and conv.get("id"):
            out["convicted_of_qid"] = conv["id"]
        out["qid"] = q
    return out


def courtlistener(case, f, model, ids) -> list[Candidate]:
    """Opinions and RECAP dockets whose case name carries the subject's family name."""
    headers = {"Authorization": f"Token {config.COURTLISTENER_TOKEN}"} if config.COURTLISTENER_TOKEN else None
    full = max([case.subject["name"]] + list(case.subject.get("aliases", [])), key=len)
    out = []
    for typ, kind in (("o", "court_opinion"), ("r", "docket")):
        for q in dict.fromkeys([f'"{case.subject["name"]}"', f'"{full}"']):
            try:
                r = f.get("https://www.courtlistener.com/api/rest/v4/search/",
                          params={"q": q, "type": typ, "order_by": "score desc"}, headers=headers,
                          purpose=f"courtlistener search ({kind})", store=False, retries=0)
                results = r.json().get("results", []) if r.status < 400 else []
            except Exception:
                continue
            for hit in results[:20]:
                name = hit.get("caseName") or hit.get("case_name") or ""
                if not model.surname_spans(name):
                    continue
                path = hit.get("absolute_url") or hit.get("docket_absolute_url") or ""
                if not path:
                    continue
                url = urllib.parse.urljoin("https://www.courtlistener.com", path)
                snip = " ".join(str(x) for x in (hit.get("court", ""), hit.get("docketNumber", ""),
                                                 hit.get("dateFiled", ""), hit.get("snippet", "")) if x)
                out.append(Candidate(url, name, "courtlistener", kind, snippet=snip[:400]))
    return out


def press(case, f, model, ids) -> list[Candidate]:
    """Web and news search (DuckDuckGo HTML, GDELT, Google News RSS): reputable press for dates and quotes, and
    court/agency pages the search engines know. Each engine is tried once; a refusing engine is skipped (R1)."""
    import sources
    from intl import country
    name = case.subject["name"]
    full = max([name] + list(case.subject.get("aliases", [])), key=len)
    loc = (case.subject.get("location", "") or "").split(",")[0]
    c = country(case.subject.get("country"))
    region = c["ddg"] if c else "wt-wt"
    queries = [f'"{name}" sentenced OR convicted OR "pleaded guilty"', f'"{name}" {loc} arrested OR charged'.strip(),
               f'"{full}" site:.gov', f'"State v. {model.display.split()[-1]}" OR "People v. {full}" OR "{name}" appeal',
               f'"{name}" "Department of Corrections" OR prison OR inmate',
               f'"{name}" "district attorney" OR prosecutor OR police OR sheriff OR bodycam OR interrogation']
    out = []
    for q in queries:  # a refused or cut query keeps what the earlier ones found
        try:
            if not sources.ddg_available(f):
                break
            for h in sources.ddg_search(f, q, region=region, limit=15):
                out.append(Candidate(h["url"], h.get("title", ""), "ddg", _kind(h["url"]), snippet=h.get("title", "")))
        except Exception:
            break
    try:  # 2017-01-01 is the start of the GDELT DOC API's full-text archive (older cases come from the other engines)
        for a in sources.gdelt_articles(f, f'"{name}" (arrested OR charged OR sentenced OR convicted)', limit=40,
                                        start="20170101"):
            out.append(Candidate(a["url"], a.get("title", ""), "gdelt", _kind(a["url"]), snippet=a.get("date", "")))
    except Exception:
        pass
    try:
        for a in sources.google_news_rss(f, f'"{name}" {loc}'.strip(), limit=30):
            out.append(Candidate(a["url"], a.get("title", ""), "google-news", _kind(a["url"])))
    except Exception:
        pass
    return out


def primary_documents(case, f, model, ids) -> list[Candidate]:
    """Court documents for every known case number (state hosts, the Supreme Court docket, CourtListener RECAP,
    DocumentCloud). Runs when a case number is known (given on the command line, or learned in the first pass)."""
    if not ids.get("case_numbers"):
        return []
    import primarydocs
    try:
        docs, _ = primarydocs.list_documents(case, f)
    except Exception:
        return []
    return [Candidate(d["url"], d.get("title", ""), "primarydocs", "court_doc",
                      snippet=f"{d.get('court', '')} {d.get('case_number', '')}",
                      meta={"archived": d.get("archived", ""), "live": d.get("live", True)}) for d in docs]


def _kind(url: str) -> str:
    if is_aggregator(url):
        return "aggregator"
    t = tier_of(url)
    if re.search(r"(?i)courtlistener\.com/opinion|law\.justia\.com/cases|caselaw\.findlaw\.com|\.uscourts\.gov|"
                 r"flcourts\.gov|courts\.state\.|isc\.idaho\.gov|supremecourt\.gov", url):
        return "court_opinion"
    if re.search(r"(?i)doc\.|corrections|bop\.gov|inmate|offender", url) and t == "T1":
        return "doc_record"
    if t == "T1":
        return "agency"
    if re.search(r"(?i)youtube\.com/watch|youtu\.be/", url):
        return "official_video"
    return "press" if t == "T2" else "search"


PRODUCERS = {"wikipedia": wikipedia, "courtlistener": courtlistener, "press": press,
             "primary_documents": primary_documents}
