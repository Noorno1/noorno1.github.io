"""Criminal-record lookup: one name in, a sourced record sheet out.

What it searches (every request goes through net.Fetcher: robots.txt, rate
limits, request log):
  * Official records — CourtListener, DOJ press releases, FBI wanted, Interpol
    red notices, UK Find Case Law, UN sanctions (records.py), the federal
    Bureau of Prisons inmate locator, and .gov / police press releases found by search.
  * Established news (T2) worldwide — DuckDuckGo (country region) and GDELT.
  * Mugshot aggregators — T4 leads only: never verified, never channel-safe,
    photos never cleared to publish; each one creates a "confirm with the
    booking agency" lead.

Rules:
  * Identity: a source counts as MATCHED only when it has the full name plus at
    least one other identifier (age / date of birth, or location). Name-only
    hits are listed as possible namesakes.
  * Arrest is not conviction: each event is labelled wanted / arrest / charge /
    plea / trial / conviction / acquittal / sentence / appeal / release.
  * Juvenile records are excluded. Minors cannot be looked up.
  * Record facts come only from T1/T2 sources; T4 aggregator data is listed
    separately as unconfirmed.
"""
from __future__ import annotations

import hashlib
import re
import sys
import urllib.parse
from collections import OrderedDict
from datetime import date, datetime

from extract import DATE_RE, dated_spans, find_dates, mentions, parse_date, sentences
from guardrails import GuardrailError, check_url
from image_provenance import hashes_from_bytes
from ingest import fetch_with_archive, ingest_url
import identity
import store
from intl import country, fold
from net import FetchRefused, Fetcher
from sources import ddg_available, ddg_search, gdelt_articles
from store import NAMESAKE_LABEL, now_iso, safe_write
from tiers import is_aggregator, registered_domain, tier_of

# Events stated as FACTS, by sentence context (not bare keywords): "he wanted to start a new life" is not a
# Wanted notice, "pleaded for his family's return" is not a court plea, "life without parole" alone is not a
# sentence being handed down. Most specific first.
EVENTS = OrderedDict([
    # U2 (bench): court and appeal events, most specific first (a reversal names a conviction, a mistrial a trial)
    ("cert_denied", r"\b(?:certiorari (?:was |is )?denied|denied (?:a |her |his |the )?(?:petition for )?(?:a )?(?:writ of )?certiorari|"
                    r"(?:supreme court )?declined to (?:hear|review|take up) (?:the|her|his|its|their) (?:case|appeal)|cert\.? denied)\b"),
    ("habeas", r"\b(?:habeas(?: corpus)? (?:petition|motion|relief|case)|petition for (?:a )?writ of habeas corpus|"
               r"(?:filed|denied|granted|dismissed) (?:a |her |his |the )?(?:federal )?habeas)\b"),
    ("reversal", r"\b(?:reversed (?:the |her |his |their )?(?:conviction|verdict|sentence)|(?:conviction|verdict|sentence)s? (?:was |were )?"
                 r"(?:overturned|reversed|vacated|thrown out|set aside)|overturned (?:the |her |his )?(?:conviction|verdict)|"
                 r"vacated (?:the |her |his )?(?:conviction|sentence)|(?:granted|ordered) (?:a |her |him )?new trial)\b"),
    ("mistrial", r"\b(?:declared a mistrial|mistrial (?:was )?declared|ended in a mistrial|hung jury|jury (?:was |became )?(?:deadlocked|hung)|"
                 r"deadlocked jury|mistrial)\b"),
    ("venue_change", r"\b(?:change of venue (?:was )?(?:granted|ordered)|granted (?:a |the )?change of venue|venue (?:was )?(?:changed|moved|transferred)|"
                     r"(?:trial|case) (?:was |will be )?(?:moved|relocated|transferred) (?:from \w+(?: \w+)? )?to\s+[A-Z]\w+(?: [A-Z]\w+)? County)\b"),
    ("filing", r"\b(?:charges were filed|filed (?:formal |criminal )?charges|(?:criminal )?complaint (?:was )?filed|information (?:was )?filed|"
               r"prosecutors filed|indictment (?:was )?(?:filed|returned|unsealed))\b"),
    ("sentence", r"(?<!be )\bsentenced\b|\bwas given (?:a )?(?:life|\d+)|\b(?:is|was|are|were|been|now) serving\b[^.;]{0,40}?\b(?:life|years?|sentences?|terms?)\b|"
                 r"\b(?:received|handed|imposed|given)\b[^.;]{0,40}?\b(?:life (?:sentences?|terms?|in prison|without)|\d+ years?\b|years? in prison|death sentence)|"
                 r"\b(?:total|combined|aggregate) sentence of\b|\bsentences? of (?:life|\d+ years?)\b|"
                 r"\bverurteilt zu|\bcondamné à|\bcondenado a"),
    ("conviction", r"\b(?:convicted|found guilty|guilty verdict|jury found (?:him|her) guilty|schuldig gesprochen|reconnu coupable|declarado culpable)\b"),
    ("acquittal", r"\b(?:acquitted|found not guilty|not guilty verdict|charges (?:were )?(?:dropped|dismissed)|case was dismissed|freigesprochen|acquitté|absuelto)\b"),
    ("plea", r"\b(?:pleaded|pled|pleads|pleading)\s+(?:not\s+)?(?:guilty|no contest)\b|\bentered (?:a )?(?:guilty |not guilty )?plea\b|"
             r"\bplea (?:deal|agreement|bargain)\b|\bguilty pleas?\b|\bchanged (?:his|her) plea\b"),
    ("charge", r"\b(?:charged with|indicted|faces? (?:\w+ )?(?:charges?|counts?)|accused of|counts? of|angeklagt|inculpé|mis en examen|acusado de|imputado)\b"),
    ("arrest", r"\b(?:arrested|taken into custody|booked into|apprehended|detained|surrendered to|festgenommen|arrêté|interpellé|detenido|arrestato)\b"),
    ("wanted", r"\b(?:is|was|are|were|remains?|been|being)\s+wanted\s+(?:by|for|in connection)\b|"
               r"\bwanted\s+by\s+(?:the\s+)?(?:police|fbi|authorities|u\.?s\.?\s+marshals|marshals|interpol|sheriff|law enforcement|detectives)\b|"
               r"\bwanted\s+for\s+(?:questioning|murder|manslaughter|robbery|assault|fraud|kidnapping|the (?:murder|killing|death|shooting))\b|"
               r"\bmost wanted\b|\bwanted (?:poster|notice|list|fugitive)\b|\bred notice\b|\bfugitive\b|\bon the run\b|"
               r"\b(?:is|was|remains?|still)\s+at large\b|\b(?:arrest )?warrant (?:was )?issued\b"),
    ("trial", r"\b(?:stood trial|went on trial|on trial|trial (?:began|started|opened|ended)|jury selection|testified|"
              r"retried|retrial (?:began|started|opened|ended)|(?:second|third) trial (?:began|started|opened|ended))\b"),
    ("appeal", r"\b(?:appealed|filed an appeal|appeals court|appellate court)\b"),
    ("transfer", r"\b(?:was |were |been )?(?:transferred|moved|relocated|sent) to (?:a |the )?(?:[A-Z][\w.'-]+ ){0,4}"
                 r"(?:Correctional (?:Institution|Facility|Center)|State Prison|Penitentiary|prison|federal prison)\b"),
    ("release", r"\b(?:released from (?:prison|jail|custody)|paroled|granted parole|released on bail|posted bond|freed from)\b"),
])
# Events that are only POSSIBLE or in the future ("could face a life sentence", "will be sentenced", "if convicted").
POSSIBLE = OrderedDict([
    ("sentence", r"\b(?:could|may|might|would|will|can)\s+(?:\w+\s+){0,2}(?:face|get|receive|serve|spend|be sentenced)\b[^.;]{0,50}?\b(?:life|years?|death|sentences?|prison)\b|"
                 r"\bfac(?:es|ing|ed)\s+(?:\w+\s+){0,4}(?:life|years?|the death penalty|death|(?:a |the )?(?:maximum |possible )?sentences?|prison)\b|"
                 r"\b(?:to be|will be|is scheduled to be|set to be|expected to be)\s+sentenced\b|\bawait(?:s|ing|ed)? sentencing\b|"
                 r"\bsentencing (?:is |was )?(?:scheduled|set)\b|\bseek(?:s|ing)? (?:the death penalty|a life sentence|life)\b"),
    ("conviction", r"\bif (?:he is |she is |they are )?convicted\b|\b(?:could|may|might|would|will) be convicted\b|"
                   r"\b(?:a|any) conviction (?:could|would|may|might|carries)\b"),
    ("plea", r"\b(?:could|may|might|would|will|expected to|is set to|plans? to)\s+(?:\w+\s+){0,2}(?:plead|enter a plea)\b"),
    ("charge", r"\b(?:could|may|might|would|will) be charged\b|\b(?:expected|likely) to be charged\b"),
    ("arrest", r"\b(?:could|may|might|would|will) be arrested\b"),
])
HEDGE = re.compile(r"(?i)\b(?:could|may|might|would|will|shall|faces?|facing|if|unless|whether|expected to|plans? to|"
                   r"set to|scheduled to|due to|likely to|possible|possibly|potential(?:ly)?|seeks?|seeking|to be|awaits?|"
                   r"awaiting|allegedly)\b[^,;:]*$")
NEGATION = re.compile(r"(?i)\b(?:not|never|no longer|without being|denied (?:being|that)|refused to be)\b[^,;:]*$")
POSSIBLE_LABEL = {"sentence": "Possible sentence (not a fact)", "conviction": "Possible conviction (not a fact)",
                  "plea": "Possible plea (not a fact)", "charge": "Possible charge (not a fact)",
                  "arrest": "Possible arrest (not a fact)"}
EVENT_LABEL = {"cert_denied": "Certiorari denied (U.S. Supreme Court)", "habeas": "Habeas corpus petition",
               "reversal": "Conviction reversed / new trial ordered", "mistrial": "Mistrial / hung jury",
               "venue_change": "Venue changed", "filing": "Charges filed", "transfer": "Transferred (custody)", "sentence": "Sentenced", "conviction": "Convicted", "acquittal": "Acquitted / dropped", "plea": "Plea",
               "charge": "Charged", "arrest": "Arrested", "wanted": "Wanted", "trial": "Trial", "appeal": "Appeal",
               "release": "Released"}
OFFENCE_RE = re.compile(r"(?i)\b(?:charged with|convicted of|pleaded guilty to|pled guilty to|guilty of|accused of|"
                        r"indicted (?:on charges of|for)|arrested (?:on suspicion of|for)|counts? of|wanted for)\s+([^.;:]{3,140})")
SENTENCE_RE = re.compile(r"(?i)\bsentenced (?:him |her )?to\s+([^.;]{3,140})")
COURT_RE = re.compile(r"\b((?:[A-Z][\w.'’-]+\s){1,5}(?:District|Circuit|Superior|Crown|Supreme|County|Magistrates'?|Federal|"
                      r"High|Criminal|Municipal|Juvenile|Sheriff)\s+Court)\b")
PLACE_RE = re.compile(r"\b(?:in|at|near)\s+((?:[A-Z][\w.'’-]+\s?){1,4}(?:County|Parish|Borough|Township|Jail|Prison|"
                      r"Penitentiary|Correctional Facility|Detention Center)?)(?:,\s*([A-Z][\w.'’-]+(?:\s[A-Z][\w.'’-]+)?))?")
AGE_RE = re.compile(r"(?i)\b(\d{1,2})[- ]year[- ]old\b|\b(?:[A-Z][a-z]+ ){1,3}[A-Z][a-z]+,\s(\d{2}),")
MUGSHOT_HINT = re.compile(r"(?i)mug ?shot|booking photo|booking|arrest photo|police photo|custody photo|jail photo|"
                          r"wanted|red notice")
FEDERAL_PD = {"fbi.gov", "justice.gov", "usmarshals.gov", "bop.gov", "ice.gov", "dea.gov", "atf.gov", "secretservice.gov",
              "dhs.gov", "uscis.gov", "state.gov"}


# ---------------------------------------------------------------- identity matching
def subject_identifiers(case) -> dict:
    return identity.subject_identifiers(case)


def identity_match(ids, text: str, when: date | None = None, url: str = "") -> tuple[str, list[str]]:
    """Returns ('matched'|'namesake?'|'mismatch', reasons). See identity.py for the rule."""
    return identity.assess(ids, text, when, url)


# ---------------------------------------------------------------- event extraction
# generic / legal-boilerplate sentences: never an event about the subject (retest 5, F3: "presumed innocent until,
# and unless, a suspect is convicted of a crime")
GENERIC = re.compile(r"(?i)\bpresumed innocent\b|\buntil,?\s*(?:and\s*)?unless\b|\bunless (?:and until|proven)\b|"
                     r"\b(?:a|any|every) (?:suspect|defendant|person|accused)\b|\bsuspects are\b|"
                     r"\bcharges are (?:merely |only )?(?:accusations|allegations)\b|\bin general\b|\btypically\b|"
                     r"\bif (?:a|someone|anyone)\b")
GENERIC_WHAT = re.compile(r"(?i)^(?:an? |the )?(?:crimes?|felony|felonies|offen[cs]es?|charges?)$")


def classify_event(sentence: str) -> tuple[str, str] | None:
    """(event, 'fact' | 'possible') from the sentence's context, or None.

    A keyword counts as a fact only when it is not hedged in its clause by a modal or future word (could, may,
    would, will, faces, if, expected to...) and not negated. Possible/future phrasing ("could face a life
    sentence", "is scheduled to be sentenced") gives a 'possible' event, never a fact."""
    facts, possible = [], []
    if GENERIC.search(sentence):
        return None
    for ev, pat in EVENTS.items():
        for m in re.finditer(pat, sentence, re.I):
            before = sentence[max(0, m.start() - 60):m.start()]
            if NEGATION.search(before) and not re.match(r"(?i)pleaded|pled|pleads", m.group(0)):
                continue
            if HEDGE.search(before):
                possible.append(ev)
                continue
            facts.append(ev)
            break
    for ev, pat in POSSIBLE.items():
        if re.search(pat, sentence, re.I):
            possible.append(ev)
    if facts:
        return facts[0], "fact"  # EVENTS order = most specific first
    if possible:
        order = list(EVENTS)
        return sorted(possible, key=order.index)[0], "possible"
    return None


def classify(sentence: str) -> str | None:
    """The event a sentence states as a fact (None for possible/future events and non-events)."""
    r = classify_event(sentence)
    return r[0] if r and r[1] == "fact" else None


def event_from_sentence(sentence: str, published=None) -> dict | None:
    """published: the page's date, which gives the year of a day written without one ("Aug. 15")."""
    r = classify_event(sentence)
    if not r:
        return None
    ev, certainty = r
    what = ""
    m = SENTENCE_RE.search(sentence) if ev == "sentence" else None
    if m:
        what = "sentenced to " + m.group(1).strip()
    m2 = OFFENCE_RE.search(sentence)
    if m2 and not GENERIC_WHAT.match(m2.group(1).strip()):
        what = (what + "; " if what else "") + m2.group(1).strip()
    where = ""
    c = COURT_RE.search(sentence)
    if c:
        where = c.group(1)
    else:
        p = PLACE_RE.search(sentence)
        if p and p.group(1) and not re.match(r"(?i)(the|a|an|his|her|their)\b", p.group(1)):
            where = ", ".join(x.strip() for x in p.groups() if x)
    # the date that belongs to the event: the first one after its keyword, else the nearest one before it
    # ("Watts, who pleaded guilty on November 6, was sentenced on November 19" -> the sentence is November 19)
    kw = re.search((EVENTS if certainty == "fact" else POSSIBLE).get(ev, EVENTS[ev]), sentence, re.I)
    pos = kw.start() if kw else 0
    spans = dated_spans(sentence, published)
    after = [d for i, d in spans if i >= pos]
    before = [d for i, d in spans if i < pos]
    when = after[0] if after else (before[-1] if before else None)
    if not when:
        y = re.search(r"\b(?:in|on|since)\s+((?:19|20)\d{2})\b", sentence)
        when = datetime(int(y.group(1)), 1, 1) if y else None
        approx = bool(y)
    else:
        approx = False
    ages = [int(a or b) for a, b in AGE_RE.findall(sentence) if (a or b)]
    return {"event": ev, "certainty": certainty, "what": what[:200], "where": where[:120], "when": when,
            "approx": approx, "ages": ages, "sentence": sentence}


# ---------------------------------------------------------------- photos
def photo_licence(page_url: str) -> str:
    dom = registered_domain(page_url)
    tier = tier_of(page_url)
    if is_aggregator(page_url):
        return "Aggregator copy: DO NOT PUBLISH. Confirm with the booking agency or court record."
    if dom in FEDERAL_PD:
        return "US federal government work: public domain (17 U.S.C. §105). Credit the agency."
    if dom == "interpol.int":
        return "Interpol public notice: use only to report on the notice; credit INTERPOL."
    if tier == "T1":
        return "Government / police release: check the agency's reuse terms; credit the agency."
    if tier == "T2":
        return "News photo: copyright of the publisher or agency. Link to it or license it; do not reuse."
    return "Unknown rights: do not publish."


def collect_photos(case, f: Fetcher, r, page_url: str, names: list[str], parent_id: str, matched: bool,
                   convicted: bool, limit: int = 3) -> list:
    out = []
    cands = []
    og = r.meta.get("og:image") or r.meta.get("twitter:image")
    for src, alt in r.images:
        a = f"{alt} {src}"
        if mentions(a, names) or MUGSHOT_HINT.search(a):
            cands.append((src, alt))
    if og and (tier_of(page_url) == "T1" or is_aggregator(page_url) or cands):
        cands.insert(0, (og, "page image"))
    seen = set()
    media_dir = case.dir / "media"
    for src, alt in cands:
        if src in seen or len(out) >= limit:
            continue
        seen.add(src)
        try:
            check_url(src)
            ir = f.get(src, store=False, purpose="record photo", retries=0)
        except (GuardrailError, FetchRefused, OSError):
            continue
        if ir.status >= 400 or not ir.content_type.startswith("image") or len(ir.body) < 2000:
            continue
        sha = hashlib.sha256(ir.body).hexdigest()
        ext = {"image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(ir.content_type.split(";")[0], ".jpg")
        media_dir.mkdir(parents=True, exist_ok=True)
        path = media_dir / f"{sha[:16]}{ext}"
        if not path.exists():
            path.write_bytes(ir.body)
        try:
            dh = hashes_from_bytes(ir.body)["dhash"]
        except Exception:
            dh = ""
        lic = photo_licence(page_url)
        caution = "" if convicted else " Arrest/booking photo: the person is presumed innocent unless convicted."
        lead = case.add_lead("media", f"Photo from {registered_domain(page_url)}: {alt[:100] or 'image'}", [parent_id],
                             source_url=page_url, found_by="record:photo", confidence=0.5 if matched else 0.2,
                             notes=f"license={lic}{caution}; file=media/{path.name}; image_url={src}; sha256={sha[:16]}; dhash={dh}; "
                                   f"identity={'matched' if matched else 'unconfirmed'}")
        out.append(lead)
    return out


# ---------------------------------------------------------------- searches
def bop_inmate(case, f: Fetcher, parent_id: str) -> list:
    """US Federal Bureau of Prisons inmate locator (federal prisoners since 1982). T1."""
    parts = case.subject["name"].split()
    if len(parts) < 2:
        return []
    try:
        r = f.get("https://www.bop.gov/PublicInfo/execute/inmateloc",
                  params={"todo": "query", "output": "json", "nameFirst": parts[0], "nameLast": parts[-1]},
                  purpose="bop inmate locator")
    except (FetchRefused, GuardrailError, OSError):
        return []
    if r.status >= 400:
        return []
    try:
        rows = r.json().get("InmateLocator", [])
    except ValueError:
        return []
    ids = subject_identifiers(case)
    out = []
    for x in rows[:10]:
        age = int(x.get("age") or 0)
        rel = x.get("actRelDate") or x.get("projRelDate") or ""
        name = f"{x.get('nameFirst', '')} {x.get('nameLast', '')}".strip()
        # a federal register entry: federal custody, a release date and a facility can contradict the known case
        status, why = identity.assess(ids, name.title(), record={"custody": "federal", "released": rel,
                                                                  "facility": x.get("faclName") or ""})
        if status != "mismatch" and age:
            # BOP lists the age NOW: exact = one anchor; within a year = approximate (weak); otherwise not him
            ok = identity.current_age_fits(ids, age)
            now = identity.age_on(ids["born"], identity.today()) if ids["born"] else None
            why = [w for w in why if w not in ("name only", "no strong anchor") and "two are needed" not in w]
            anchors = [w for w in why if w in ("facility", "case number", "judge", "location", "known sentence")]
            if ok is False:
                status, why = "mismatch", why + [f"age {age} does not fit the date of birth (would be {now} now)"
                                                 if now is not None else f"age {age} outside the known age range"]
            else:
                if now is not None and now == age:
                    anchors.append(f"age {age} fits the date of birth now")
                elif ok:
                    why.append(f"approximate age only ({age}; the date of birth gives {now} now)" if now is not None
                               else f"age {age} in the known range (approximate)")
                why = ["full name"] + anchors + [w for w in why[1:] if w not in anchors]
                status = "matched" if len(anchors) >= 2 else "namesake?"
                if status == "namesake?":
                    why.append("possible namesake: name and age alone never identify a federal inmate")
        label = {"matched": "identity matched", "namesake?": "possible namesake",
                 "mismatch": NAMESAKE_LABEL}[status]
        lead = case.add_lead("document", f"Federal Bureau of Prisons: {name}, age {age or 'not listed'}, "
                             f"register no. {x.get('inmateNum')}, {x.get('faclName') or 'facility not listed'}; "
                             f"release {rel or 'not listed'} — {label}", [parent_id],
                             source_url="https://www.bop.gov/inmateloc/", found_by="record:bop",
                             confidence={"matched": 0.6, "namesake?": 0.3, "mismatch": 0.05}[status],
                             notes=identity.note(status, why))
        case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=f"{x.get('nameFirst')} {x.get('nameLast')} {x.get('inmateNum')}").tier = "T1"
        out.append(lead)
    return out


def search_record_pages(case, f: Fetcher, name: str) -> list[dict]:
    c = country(case.subject.get("country"))
    region = c["ddg"] if c else "wt-wt"
    loc = case.subject.get("location", "").split(",")[0]
    q_events = "arrested OR charged OR sentenced OR convicted OR indicted OR wanted"
    full = max([case.subject["name"]] + list(case.subject.get("aliases", [])), key=len)
    queries = [f'"{name}" {q_events}', f'"{name}" {loc} {q_events}'.strip(), f'"{name}" site:.gov',
               f'"{name}" sentenced', f'"People v. {full}" OR "State v. {full}" OR "{name}" "case number"',
               f'"{name}" "Department of Corrections" OR "Correctional Institution" OR transferred prison',
               f'"{name}" sheriff OR police OR "district attorney" OR prosecutor',
               f'"{name}" mugshot OR booking',
               # U1: court opinions (labelled copies: Justia, FindLaw, CourtListener)
               f'"{full}" site:law.justia.com OR site:caselaw.findlaw.com OR site:courtlistener.com']
    hits, seen = [], set()
    for q in queries:
        for h in ddg_search(f, q, region=region, limit=20):
            if h["url"] not in seen:
                seen.add(h["url"])
                hits.append({**h, "via": "ddg"})
    gq = f'"{name}" (arrested OR charged OR sentenced OR convicted)'
    arts = gdelt_articles(f, gq, limit=40, start="20170101")  # GDELT's default window is only 3 months
    if c:
        arts += gdelt_articles(f, f"{gq} sourcecountry:{c['gdelt']}", limit=30, start="20170101")
    for a in arts:
        if a["url"] not in seen:
            seen.add(a["url"])
            hits.append({"url": a["url"], "title": a["title"], "via": "gdelt", "date": a.get("date", "")})
    import discover
    if not ddg_available(f):  # DuckDuckGo answered with its bot challenge: use the fallbacks
        for h in discover.news(case, f, min(case.leads), found_by="news"):
            if h["url"] not in seen:
                seen.add(h["url"])
                hits.append(h)
    return hits


def _judge_page(case, f, ids, url: str, tier: str, st: dict, context: str = "") -> dict:
    """After ingest_url: identity verdict of the fetched page, its record events and learned case facts. context is
    text from the source's own address (e.g. the case number in a court's file path) that counts as page text.
    Returns the (possibly updated) subject identifiers."""
    doc = st["doc"]
    if doc is None or st["how"] in ("unreachable", "blocked", "gone", "already"):
        return ids
    raw_path = next((case.dir / e.raw_file for e in case.evidence_for(doc.lead_id) if e.raw_file), None)
    text = raw_path.read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1] if raw_path and raw_path.exists() else ""
    status, why = identity_match(ids, (context + "\n" + text) if context else text, url=url)
    if status == "mismatch" and why[-1] == "full name not found":
        status = "unconfirmed"  # the page answered (HTTP 200): never dead; re-assessed once case facts are known
    if store.TITLE_ONLY in identity.reason_of(doc.notes):  # judged on its title before: the page decides now
        doc.notes = case.strip_identity(doc.notes)
        if doc.status in ("namesake?", "not-subject"):
            doc.status = "open"
    if not identity.parse_note(doc.notes):
        doc.notes += "; " + identity.note(status, why)
    if status == "unconfirmed":
        doc.notes += " | subject not named in full on the page (kept open)"
        return ids
    if status == "mismatch":  # kept and labelled, with the reason
        doc.status = "not-subject"
        doc.notes += f" | {NAMESAKE_LABEL}: {why[-1]}"
        return ids
    _page_events(case, f, ids, url, doc, tier, text, raw_path, status)
    if status == "matched" and learn_facts(case, doc, text, raw_path):
        ids = subject_identifiers(case)
    return ids


def docket_documents(case, f, llm, parent_id: str, limit: int = 12) -> dict:
    """A4 (retest 4) + U1 (bench): read the court's own public documents for the case (primarydocs: Colorado
    cases-of-interest folders, per-state court hosts, the U.S. Supreme Court docket, CourtListener opinions and free
    RECAP files, DocumentCloud). Each is judged by the two-anchor rule like any page; an official court document is
    a T1 source, a mirror is labelled ("copy of court opinion", "public-record copy"). A court's file path carries the
    case number and court; a scanned PDF without a text layer is marked needs-OCR and nothing is read from it."""
    import primarydocs
    docs, notes = primarydocs.list_documents(case, f)
    # a second pass (new case numbers learned) reads only the documents it did not list before
    done = set(((case.meta.get("steps") or {}).get("court_docket") or {}).get("documents", {}).get("listed_urls", []))
    todo = [d for d in docs if d["url"] not in done][:limit]
    out = {"listed": len(docs), "read": 0, "needs_ocr": 0, "notes": notes, "documents": [d["url"] for d in todo]}
    ids = subject_identifiers(case)
    for d in todo:
        where = f"{d['court']}, case {d['case_number']}" if d["case_number"] else d["source"]
        st = ingest_url(case, f, llm, d["url"], parent_id, "record:docket", max_claims=10,
                        title_hint=f"{where}: {d['title']}", archived=d.get("archived", "") if not d.get("live", True) else "",
                        live_ok=d.get("live", True))
        doc = st["doc"]
        if doc is not None and st["how"] not in ("unreachable", "blocked", "gone"):
            out["read"] += 1
            doc.notes += f"; court document ({d['kind']}); source: {d['source']}"
            if d["case_number"]:
                doc.notes += f"; case={d['case_number']}"
            if d.get("label"):
                doc.notes += f"; {d['label']}"
            if st.get("extract") == "pdf without a text layer":
                out["needs_ocr"] += 1
                doc.notes += "; needs-OCR (scanned PDF, no text layer: nothing read from it, not guessed)"
                continue
        ctx = f"Court file path: case {d['case_number']}, {d['court']}." if d["case_number"] else ""
        ids = _judge_page(case, f, ids, d["url"], tier_of(d["url"]), st, context=ctx)
    prev = ((case.meta.get("steps") or {}).get("court_docket") or {}).get("documents") or {}
    case.meta.setdefault("steps", {}).setdefault("court_docket", {})["documents"] = {
        "listed": max(out["listed"], prev.get("listed", 0)), "read": prev.get("read", 0) + out["read"],
        "needs_ocr": prev.get("needs_ocr", 0) + out["needs_ocr"], "notes": notes,
        "listed_urls": sorted(done | {d["url"] for d in docs})}
    return out


def doc_detail_pages(case, f, llm, parent_id: str, limit: int = 3) -> dict:
    """U3 (bench): a corrections department's PERSON page for the subject, never its search form. Candidates: the
    department's detail address for a number a matched source stated (discover.DOC_DETAIL), and search hits on the
    department's own site whose address carries a person number. A page counts as a DOC record only when it is the
    detail page and matches two anchors itself; otherwise it is kept, labelled, and not counted."""
    import discover
    ids = subject_identifiers(case)
    name = case.subject["name"]
    states = [x for x in dict.fromkeys([ids.get("custody_state"), ids.get("state")]) if x]
    cands = []
    for v in (case.meta.get("case_facts") or {}).get("doc_numbers", []):
        pre, num = (v.split(" ", 1) + [""])[:2]
        st = discover.DOC_NUMBER_STATE.get(pre.upper()) or (states[0] if states else None)
        if st in discover.DOC_DETAIL:
            label, tmpl = discover.DOC_DETAIL[st]
            cands.append((st, tmpl.format(num=urllib.parse.quote(num)), label.format(num=num),
                          f"number {v} stated by a matched source"))
    for st in states:
        if st not in discover.STATE_DOC:
            continue
        form = discover.STATE_DOC[st][1]
        host = urllib.parse.urlsplit(form).hostname or ""
        for h in ddg_search(f, f'"{name}" site:{host}', limit=10):
            u = h["url"]
            if u.rstrip("/") != form.rstrip("/") and discover.DOC_DETAIL_RE.search(u) and not discover.DOC_FORM_RE.search(u):
                cands.append((st, u, f"{discover.STATE_DOC[st][0].split(' — ')[0]} — person page",
                              "search result on the department's own site"))
    out = {"candidates": len(cands), "read": 0, "counted": 0, "pages": []}
    seen = set()
    for st, url, label, why in cands:
        if url in seen or len(seen) >= limit:
            continue
        seen.add(url)
        res = ingest_url(case, f, llm, url, parent_id, "record:doc", max_claims=6, title_hint=f"{label} (person page)")
        doc = res["doc"]
        if doc is None or res["how"] in ("unreachable", "blocked", "gone"):
            continue
        out["read"] += 1
        ids = _judge_page(case, f, ids, url, tier_of(url), res)
        matched = identity.parse_note(doc.notes) == "matched"
        out["counted"] += int(matched)
        doc.notes += (f"; DOC detail page (the person's record, not the search form), {st}; why fetched: {why}; "
                      + ("counts: the page itself matches two anchors" if matched
                         else "NOT counted: the page does not match two anchors"))
        out["pages"].append({"url": url, "state": st, "counted": matched})
    case.meta.setdefault("steps", {})["doc_detail"] = out
    return out


# ---------------------------------------------------------------- main
def run(case, f: Fetcher, llm, parent_id: str | None = None, budget: int = 40) -> dict:
    import records
    if case.profile != "crime":
        raise GuardrailError("record lookups are only available in the crime profile")
    # F5 (retest 5): one "today" for the whole run, kept in the case so a replay decides ages the same way
    case.meta.setdefault("run_date", date.today().isoformat())
    identity.RUN_DATE = date.fromisoformat(case.meta["run_date"])
    case.meta["record_budget"] = budget
    import config
    import timing
    clock = timing.Clock(case, "record", limit=config.CRIME_TIME_LIMIT)
    replaying = bool(case.meta.get("replay_of"))
    try:
        import trafilatura  # noqa: F401
        has_traf = True
    except ImportError:
        has_traf = False
    case.meta["extractor"] = "trafilatura" if getattr(f, "use_trafilatura", False) and has_traf else "builtin"
    ids = subject_identifiers(case)
    if ids["born"]:
        today = identity.today()
        if today.year - ids["born"].year - ((today.month, today.day) < (ids["born"].month, ids["born"].day)) < 18:
            raise GuardrailError("the subject is a minor: record lookups are refused")
    name = case.subject["name"]
    root = parent_id or min(case.leads)
    rec = case.add_lead("document", f"Criminal-record search for {name}", [root], found_by="record", confidence=0.9)
    import discover
    stats = {"official": records.run(case, f, llm, name, rec.lead_id)}
    stats["state_links"] = len(discover.state_links(case, rec.lead_id))
    clock.mark("official registers")
    # known cases: the identity-matched Wikipedia article and the sources it cites
    wiki = discover.wikipedia(case, f, llm, rec.lead_id, found_by="record:wikipedia", max_refs=30)
    stats["wikipedia"] = len(wiki["pages"])
    for doc in wiki["pages"]:
        raw_path = next((case.dir / e.raw_file for e in case.evidence_for(doc.lead_id) if e.raw_file), None)
        text = raw_path.read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1] \
            if raw_path and raw_path.exists() else ""
        _page_events(case, f, ids, doc.source_url, doc, tier_of(doc.source_url), text, raw_path, "matched")
        learn_facts(case, doc, text, raw_path)
    ids = subject_identifiers(case)  # learned case facts are anchors from here on
    clock.mark("wikipedia seed")
    hits = [{"url": l.source_url, "title": l.summary, "via": "wikipedia-ref", "lead": l} for l in wiki["refs"]]
    known = {h["url"] for h in hits}
    hits += [h for h in search_record_pages(case, f, name) if h["url"] not in known]
    # official and established-news pages first, then aggregators
    order = {"T1": 0, "T2": 1, "T4": 2, "T3": 3}
    hits.sort(key=lambda h: order.get(tier_of(h["url"]), 9))
    clock.mark("search")
    fetched = 0
    for h in hits:
        if fetched >= budget:
            break
        if not replaying and clock.past(0.6):  # U8: most of the time limit used: stop fetching new pages
            case.meta["record_budget"] = fetched  # recorded, so a replay stops at the same page
            case.meta["time_cut"] = {"pages_read": fetched, "pages_left": len(hits) - hits.index(h),
                                     "after_s": round(clock.elapsed())}
            print(f"[time] record: {round(clock.elapsed())}s used of {clock.limit}s: no more pages are fetched "
                  f"({len(hits) - hits.index(h)} left unread; recorded in case.json time_cut)", file=sys.stderr)
            break
        url, tier = h["url"], tier_of(h["url"])
        try:
            check_url(url)
        except GuardrailError:
            continue
        if tier == "T3":
            if not h.get("lead"):
                case.add_lead("mention", h["title"], [rec.lead_id], source_url=url, found_by=f"record:{h['via']}",
                              confidence=0.2)
            continue
        fetched += 1
        if is_aggregator(url):
            lead = case.add_lead("mention", f"Mugshot aggregator listing: {h['title']}", [rec.lead_id], source_url=url,
                                 found_by="record:aggregator", confidence=0.2,
                                 notes="T4: unconfirmed copy of a booking record. Confirm with the booking agency or court.")
            r, how = fetch_with_archive(f, url, purpose="aggregator")
            if r is not None:
                case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=r.title)
                text = r.raw.get("main") or r.raw.get("text", "")
                status, why = identity_match(ids, text, url=url)
                agency = re.search(r"(?i)((?:[A-Z][\w.'-]+\s){1,4}(?:County )?(?:Sheriff'?s? Office|Police Department|Jail|Detention Center|Department of Corrections))", text)
                lead.notes += f" | identity {status} ({', '.join(why)})"
                if agency:
                    case.add_lead("document", f"Confirm with the booking agency: {agency.group(1).strip()} (named on aggregator page)",
                                  [lead.lead_id], found_by="record:confirm", confidence=0.2)
                collect_photos(case, f, r, url, ids["names"], lead.lead_id, status == "matched", False)
            continue
        st = ingest_url(case, f, llm, url, rec.lead_id, f"record:{h['via']}", max_claims=8, title_hint=h["title"],
                        into=h.get("lead"), lead_type=h["lead"].type if h.get("lead") else "document")
        ids = _judge_page(case, f, ids, url, tier, st)
    # federal register AFTER the case facts are known: custody, facility and sentence can contradict a namesake
    # pages saved before the case facts were known are checked again with them (Wikipedia seeds court, judge,
    # case number, facility, custody state and sentence); a page that becomes a match gives its events and facts
    clock.mark("pages")
    second_hop(case, f, llm, rec.lead_id, stats, clock)
    stats["pages"] = fetched
    clock.mark("corroboration and late facts")
    sheet = write_sheet(case, llm)
    clock.mark("record sheet")
    stats["timings"] = clock.finish()
    stats["sheet"] = str(sheet)
    stats["suggested_role"] = suggest_role(case)
    return stats


def second_hop(case, f, llm, rec_id: str, stats: dict, clock=None) -> dict:
    """After the pages are read: re-check identity with the learned facts, learn what verified pages agree on, then
    the custody (BOP, state DOC) and court-document steps that need those facts, then corroboration. Shared by the
    record lookup and the v2 pipeline."""
    import discover
    mark = clock.mark if clock is not None else (lambda *_a, **_k: None)
    stats.setdefault("agreed_facts", {})
    stats["reassessed"] = refresh_identity(case, f)
    # F1 (retest 5): facts that independent verified news pages agree on (the case number, the facility) are learned
    # BEFORE the docket and DOC steps, which need them
    stats["agreed_facts"] = agreement_round(case, f)
    mark("identity and agreement")
    stats["bop"] = len(bop_inmate(case, f, rec_id))
    links = discover.custody_links(case, rec_id)
    steps = case.meta.get("steps") or {}
    stats["custody"] = {"states_searched": steps.get("doc_lookup", []), "links_added": len(links),
                        "detail_pages": doc_detail_pages(case, f, llm, rec_id)}
    mark("custody (BOP, DOC)")
    links = discover.court_docket(case, rec_id)
    docs = docket_documents(case, f, llm, rec_id)
    mark("court documents")
    steps = case.meta.get("steps") or {}
    stats["docket"] = {**(steps.get("court_docket") or {}), "links_added": len(links), "documents_read": docs["read"]}
    stats["reassessed"] += refresh_identity(case, f)
    from ingest import corroborate_all
    stats["corroborated"] = corroborate_all(case)
    case.recompute_statuses()  # references must be verified before they can corroborate the article citing them
    stats["corroborated"] += discover.corroborate_cited(case)
    case.recompute_statuses()
    late = agreement_round(case, f)  # pages verified only now can agree on more facts
    if late:
        for k, v in late.items():
            stats["agreed_facts"].setdefault(k, []).extend(v)
        discover.custody_links(case, rec_id)
        if late.get("doc_numbers") or late.get("custody_state"):
            stats["custody"]["detail_pages_late"] = doc_detail_pages(case, f, llm, rec_id)
        n_before = len(case.leads)
        discover.court_docket(case, rec_id)
        if late.get("case_numbers"):
            docket_documents(case, f, llm, rec_id)
            refresh_identity(case, f)
        steps = case.meta.get("steps") or {}
        stats["docket"].update({**(steps.get("court_docket") or {}), "links_added": stats["docket"]["links_added"]
                                + len(case.leads) - n_before})
        stats["custody"]["states_searched"] = steps.get("doc_lookup", [])
        stats["corroborated"] += corroborate_all(case)
        case.recompute_statuses()
    return stats


def verification_alarm(case) -> str:
    """'' unless the run verified nothing: then a loud warning (the 0-verified live regression must never pass
    quietly). The lookup exits 4 on it."""
    if any(l.status == "verified" for l in case.leads.values()):
        return ""
    matched = [l for l in case.leads.values() if l.type in ("claim", "document", "mention")
               and l.status not in ("dead", "not-subject") and identity.parse_note(l.notes) == "matched"]
    if not matched:
        return ("WARNING: 0 leads verified and no identity-matched source was found. Check the sources marked "
                "unavailable at the top of the record sheet, add identifiers (--dob, --location, --case-number) and "
                "run again.")
    return (f"WARNING: 0 leads verified, but {len(matched)} identity-matched lead(s) exist (e.g. "
            f"{', '.join(l.lead_id for l in matched[:5])}). Something stopped verification: check that pages gave "
            f"text (raw/*.txt, 'extractor returned no text' notes) and run tools/check_watts.py --replay.")


def agreement_round(case, f) -> dict:
    """Corroborate, recompute statuses, learn the facts verified pages agree on (learn_agreed_facts), then re-check
    identity with them: pages that now have two anchors become matches and record their facts. Returns new facts."""
    from ingest import corroborate_all
    corroborate_all(case)
    case.recompute_statuses()
    new = learn_agreed_facts(case)
    if refresh_identity(case, f) or new:  # a page that states a known fact (the facility) can match on it now
        corroborate_all(case)
        case.recompute_statuses()
    if corroborate_facts(case):
        case.recompute_statuses()
    return new


def corroborate_facts(case) -> int:
    """A fact lead (record:fact: case number, facility, sentence, prison term, date of birth) is corroborated by
    another fact page (identity-matched, or verified by agreement) on a different domain that states the same value,
    however it is worded ('18CR2003' = '2018CR2003'; Wikipedia's Dodge sentence = a news report of the move).
    Returns the corroborations added."""
    pages = _fact_pages(case)
    names = subject_identifiers(case)["names"]
    stated = []
    for doc, text, raw_path, how in pages:
        found = identity.facts_in(text.split("=== MAIN ARTICLE TEXT ===", 1)[-1], names)
        src = next((e for e in case.evidence_for(doc.lead_id) if e.raw_sha256), None)
        if src:
            stated.append((doc, src, {(k, identity.fact_sig(k, v)) for k, vals in found.items() for v in vals}))
    added = 0
    for lead in sorted(case.leads.values(), key=lambda l: l.lead_id):
        if lead.type != "claim" or "fact=" not in (lead.notes or "") or lead.status in ("verified", "dead", "not-subject"):
            continue
        pairs = re.findall(r"\bfact=([a-z_]+); value=([^;|]+)", lead.notes)
        # every fact the sentence states must be stated by the other page; custody and its state follow from the
        # facility, so they are not asked for separately when the facility is there
        need = [(k, v.strip()) for k, v in pairs if not (k in ("custody", "custody_state")
                                                          and any(x == "facilities" for x, _ in pairs))]
        if not need:
            continue
        sigs_needed = {(k, identity.fact_sig(k, v)) for k, v in need}
        label = "; ".join(f"{FACT_LABEL.get(k, k)}: {v}" for k, v in need)
        own = registered_domain(lead.source_url)
        have = {e.raw_file for e in case.evidence_for(lead.lead_id)}
        for doc, src, sigs in stated:
            if not sigs_needed <= sigs or registered_domain(doc.source_url) == own or src.raw_file in have:
                continue
            ev = case.add_evidence(lead.lead_id, src.url, "corroboration",
                                   {"raw_file": src.raw_file, "sha256": src.raw_sha256, "fetched_at": src.fetched_at},
                                   quote=f"same fact ({label}) stated by an independent source")
            ev.tier = tier_of(doc.source_url)
            have.add(src.raw_file)
            added += 1
    return added


def refresh_identity(case, f, rounds: int = 3) -> int:
    """Re-assess every saved page against the case facts learned so far. A page that becomes identity-matched gives
    its record events (if not taken yet) and teaches its own case facts, which can match further pages: repeated
    until nothing changes. Returns the number of pages whose identity changed."""
    total = 0
    for _ in range(rounds):
        n = case.reassess_identity()
        total += n
        newly = list(getattr(case, "last_reassessed_matched", []))
        for lid in newly:
            doc = case.leads[lid]
            raw_path = next((case.dir / e.raw_file for e in case.evidence_for(lid) if e.raw_file), None)
            text = raw_path.read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1] \
                if raw_path and raw_path.exists() else ""
            if not text:
                continue
            if not any(ch.found_by == "record:event" for ch in case.children(lid)):
                _page_events(case, f, subject_identifiers(case), doc.source_url, doc, tier_of(doc.source_url), text,
                             raw_path, "matched")
            learn_facts(case, doc, text, raw_path)
        if not n:
            break
    return total


FACT_LABEL = {"case_numbers": "Case number", "judges": "Judge", "courts": "Court", "facilities": "Custody facility",
              "custody_state": "Custody state", "sentence": "Sentence", "sentence_terms": "Prison term",
              "dob": "Date of birth", "prosecutors": "Prosecutor", "prosecutor_offices": "Prosecuting office",
              "agencies": "Investigating agency", "charges": "Charge"}


def learn_facts(case, doc, text: str, raw_path, allow=None) -> dict:
    """Case facts (case number, judge, court, custody facility, sentence, prison terms, date of birth) stated on an
    identity-matched page: learned as identity anchors and recorded as fact leads quoting the page. allow(key, value)
    limits it to the facts other sources agree on (learn_agreed_facts)."""
    main = text.split("=== MAIN ARTICLE TEXT ===", 1)[-1]
    new = identity.learn_case_facts(case, main, allow=allow, names=subject_identifiers(case)["names"])
    if not new:
        return new
    sents = sentences(main)
    for key, vals in new.items():
        for v in (vals if isinstance(vals, list) else [vals]):
            probe = identity.CODE_TO_STATE.get(v, v) if key == "custody_state" else v
            if key == "dob":  # quote the sentence with the birth date as the page writes it
                d = date.fromisoformat(v)
                probe = next((x for x in sents if any(d == (dd.date() if hasattr(dd, "hour") else dd)
                                                     for _, dd in dated_spans(x))), v)
            words = [w for w in re.findall(r"[a-z0-9]+", probe.lower()) if len(w) > 2][:3]
            if key == "sentence_terms":  # "48 years ... pregnancy": the years and the count's key word
                w = identity.CRIME_WORD_RE.search(v)
                words = [v.split()[0], "years"] + ([w.group(0).lower()] if w else [])
            quote = next((x for x in sents if all(w in x.lower() for w in words)), "")
            if not quote and words:  # a short line (a court caption): quote the text around it, as on the page
                flat = " ".join(main.split())
                i = flat.lower().find(words[0])
                if i >= 0:
                    a_, b_ = max(0, flat.rfind(". ", 0, max(0, i - 80)) + 2 if i > 80 else 0), flat.find(". ", i + 60)
                    quote = flat[a_:b_ + 1 if b_ > 0 else min(len(flat), i + 200)].strip()
            if not quote:
                continue
            cl = case.add_lead("claim", quote, [doc.lead_id], source_url=doc.source_url, found_by="record:fact",
                               confidence=0.7, notes=f"fact={key}; value={v}; identity=matched (from {doc.lead_id})")
            if f"fact={key}" not in (cl.notes or ""):  # the sentence was already a claim (or a record event): tag it
                cl.notes = (cl.notes + "; " if cl.notes else "") + f"fact={key}; value={v}"
            if cl.found_by != "record:event":  # a record event keeps its label, with the fact tagged
                cl.found_by = "record:fact"
            src = next((e for e in case.evidence_for(doc.lead_id) if e.raw_sha256), None)
            ev = case.add_evidence(cl.lead_id, src.url if src else doc.source_url, "source",
                                   {"raw_file": src.raw_file if src else "", "sha256": src.raw_sha256 if src else "",
                                    "fetched_at": src.fetched_at if src else ""}, quote=quote)
            ev.tier = tier_of(doc.source_url)
    return new


def _fact_pages(case) -> list:
    """Fetched pages that may teach case facts: identity-matched pages, and established-news or official pages
    verified by agreement (two or more of their facts agree with identity-matched sources). (doc, text, raw_path, how)"""
    out = []
    for doc in sorted(case.leads.values(), key=lambda l: l.lead_id):
        if doc.type not in ("document", "mention") or doc.status in ("not-subject", "dead", "needs-public-confirm"):
            continue
        how = identity.parse_note(doc.notes)
        if how == "matched":
            pass
        elif doc.status == "verified" and "verified by agreement" in doc.notes and tier_of(doc.source_url) in ("T1", "T2"):
            how = "agreement"
        else:
            continue
        raw_path = next((case.dir / e.raw_file for e in case.evidence_for(doc.lead_id) if e.raw_file), None)
        if not raw_path or not raw_path.exists():
            continue
        text = raw_path.read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1]
        out.append((doc, text, raw_path, how))
    return out


def learn_agreed_facts(case) -> dict:
    """F1 (retest 5): case facts from pages verified by agreement. Such a page has the subject's name and agrees with
    matched sources, but only one identity anchor, so its facts are not taken on its word alone: a value is learned
    when two or more independent domains among the fact pages state it (or a matched page already taught it). Once
    learned (a case number, the facility), it is an anchor: the next identity pass matches those pages on two anchors,
    and only then are their own facts recorded and credited. Returns the newly learned facts."""
    pages = _fact_pages(case)
    names = subject_identifiers(case)["names"]
    known = case.meta.get("case_facts") or {}
    seen: dict[tuple[str, str], set] = {}
    stated: dict[str, dict] = {}
    for doc, text, raw_path, how in pages:
        main = text.split("=== MAIN ARTICLE TEXT ===", 1)[-1]
        found = identity.facts_in(main, names)
        stated[doc.lead_id] = found
        dom = registered_domain(doc.source_url)
        for key, vals in found.items():
            for v in vals:
                seen.setdefault((key, identity.fact_sig(key, v)), set()).add(dom)
    agreed = {k for k, doms in seen.items() if len(doms) >= 2}
    for key, vals in known.items():
        for v in (vals if isinstance(vals, list) else [vals]):
            agreed.add((key, identity.fact_sig(key, v)))

    def allow(key, val):
        return (key, identity.fact_sig(key, val)) in agreed
    new: dict = {}
    for doc, text, raw_path, how in pages:
        if how != "agreement" or not stated.get(doc.lead_id):
            continue
        main = text.split("=== MAIN ARTICLE TEXT ===", 1)[-1]
        got = identity.learn_case_facts(case, main, allow=allow, names=names)  # anchors only; no fact leads yet
        for key, vals in got.items():
            for v in (vals if isinstance(vals, list) else [vals]):
                new.setdefault(key, []).append(v)
                doc.notes += f"; fact {key}={v} agreed by {len(seen.get((key, identity.fact_sig(key, v)), ()))} domains"
    return new


def _page_events(case, f: Fetcher, ids, url: str, doc, tier: str, text: str, raw_path, status: str) -> int:
    """Record events (arrest, charge, plea, sentence...) from one fetched page, tagged with its identity verdict."""
    main = text.split("=== MAIN ARTICLE TEXT ===", 1)[-1]
    published = identity.source_date(text, url)
    events = 0
    for s in sentences(main):
        if not mentions(s, ids["names"]):
            continue  # an event needs a sentence that names the subject (retest 5, F3); "He was…" alone is not enough
        e = event_from_sentence(s, published)
        if not e:
            continue
        if e["ages"] and all(a < 18 for a in e["ages"]):
            continue  # juvenile record: excluded
        when = e['when'].date() if e['when'] else None
        certainty = e["certainty"]
        if certainty == "fact" and when and published and when > published and not e["approx"]:
            certainty = "possible"  # a date after the page was published: a scheduled (future) event
        note = (f"event={e['event']}; certainty={certainty}; what={e['what']}; where={e['where']}; "
                f"when={when.isoformat() if when else ''}{' (year only)' if e['approx'] else ''}; "
                f"published={published.isoformat() if published else ''}; identity={status}")
        cl = case.add_lead("claim", s, [doc.lead_id], source_url=url, found_by="record:event",
                           confidence=0.7 if status == "matched" else 0.35, notes=note)
        cl.found_by, cl.notes = "record:event", case.clean(note)  # also when the sentence was already a claim
        ev = case.add_evidence(cl.lead_id, url, "source", {"raw_file": str(raw_path.relative_to(case.dir)) if raw_path else "",
                                                              "sha256": next((x.raw_sha256 for x in case.evidence_for(doc.lead_id)), ""),
                                                              "fetched_at": now_iso()}, quote=s)
        ev.tier = tier_of(url)
        events += 1
    # a document file (court PDF, text copy) carries no page photos: it is not fetched a second time
    is_file = re.search(r"(?i)\.(pdf|txt|docx?)(?:$|[?#])", urllib.parse.urlsplit(url).path or "")
    r, _ = fetch_with_archive(f, url, purpose="record photos") if (events or tier == "T1") and not is_file else (None, "")
    if r is not None:
        convicted = any(re.search(EVENTS["conviction"], x, re.I) or re.search(EVENTS["sentence"], x, re.I) for x in [main])
        collect_photos(case, f, r, url, ids["names"], doc.lead_id, status == "matched", convicted)
    return events


# ---------------------------------------------------------------- record sheet
def _events(case):
    rows = []
    for l in case.leads.values():
        if l.found_by != "record:event":
            continue
        kv = dict(x.split("=", 1) for x in l.notes.split("; ") if "=" in x)
        kv["identity"] = identity.parse_note(l.notes) or kv.get("identity", "")
        if l.status == "verified" and "verified by agreement" in l.notes:
            kv["identity"] = "matched"  # 2+ reputable sources agree, one identity-matched
        rows.append((l, kv))
    return rows


def suggest_role(case) -> str:
    rows = [(l, kv) for l, kv in _events(case) if kv.get("identity") == "matched" and l.status == "verified"
            and kv.get("certainty", "fact") == "fact"]
    kinds = {kv.get("event") for _, kv in rows}
    if kinds & {"conviction", "sentence"}:
        return "convicted"
    if kinds & {"charge", "plea", "trial", "wanted"}:
        return "charged"
    return ""


def event_label(kv: dict) -> str:
    ev = kv.get("event")
    if kv.get("certainty") == "possible":
        return POSSIBLE_LABEL.get(ev, f"Possible {ev} (not a fact)")
    return EVENT_LABEL.get(ev, ev or "—")


GUILTY_PLEA = re.compile(r"(?i)\b(?:pleaded|pled|pleads)\s+guilty\b|\bguilty pleas?\b|\bplea (?:deal|agreement)\b")


def resolve_timeline(case, rows=None) -> dict:
    """Known case dates from the matched, verified facts (the guilty plea / conviction date), then: a conviction or
    sentence taken from a page PUBLISHED BEFORE that date cannot be a fact; it is demoted to 'possible' (the lead's
    note says why). Returns {'plea': date|None, 'demoted': [lead ids], 'timeline': [(date, event, lead)]}."""
    from datetime import date as _d
    rows = rows if rows is not None else _events(case)

    def day(x):
        try:
            return _d.fromisoformat((x or "")[:10])
        except ValueError:
            return None
    ok = [(l, kv) for l, kv in rows if kv.get("identity") == "matched" and l.status == "verified"
          and kv.get("certainty", "fact") == "fact"]
    pleas = [day(kv.get("when")) for l, kv in ok if "year only" not in kv.get("when", "") and day(kv.get("when"))
             and (kv.get("event") == "conviction" or (kv.get("event") == "plea" and GUILTY_PLEA.search(l.summary)
                                                       and not re.search(r"(?i)not guilty", l.summary)))]
    plea = min(pleas) if pleas else None
    demoted = []
    for l, kv in rows:
        pub = day(kv.get("published"))
        if plea and pub and pub < plea and kv.get("event") in ("conviction", "sentence") \
                and kv.get("certainty", "fact") == "fact":
            kv["certainty"] = "possible"
            reason = f"published {pub.isoformat()}, before the guilty plea on {plea.isoformat()}"
            if "certainty=" in l.notes:
                l.notes = l.notes.replace("certainty=fact", "certainty=possible", 1)
            else:
                l.notes = l.notes.replace(f"event={kv['event']};", f"event={kv['event']}; certainty=possible;", 1)
            if "demoted=" not in l.notes:
                l.notes += f"; demoted={reason}"
            demoted.append(l.lead_id)
    timeline = sorted(((day(kv.get("when")), kv.get("event"), l) for l, kv in ok
                       if kv.get("certainty", "fact") == "fact" and day(kv.get("when"))), key=lambda x: (x[0], x[2].lead_id))
    return {"plea": plea, "demoted": demoted, "timeline": timeline}


def record_digest(case) -> dict:
    """Matched, verified events merged by (event, month, offence), the unconfirmed rest, and an overall status."""
    rows = _events(case)
    tl = resolve_timeline(case, rows)
    possible = [(l, kv) for l, kv in rows if kv.get("certainty") == "possible" and l.status != "not-subject"]
    rows = [(l, kv) for l, kv in rows if kv.get("certainty", "fact") == "fact"]
    matched = [(l, kv) for l, kv in rows if kv.get("identity") == "matched" and l.status == "verified"]
    unconf = [(l, kv) for l, kv in rows if (l, kv) not in matched]
    namesake = [(l, kv) for l, kv in unconf if kv.get("identity") != "matched" and l.status != "not-subject"]
    pending = [(l, kv) for l, kv in unconf if kv.get("identity") == "matched"]
    merged: "OrderedDict[tuple, dict]" = OrderedDict()
    for l, kv in sorted(matched, key=lambda x: (x[1].get("when") or "9999", x[0].lead_id)):
        key = (kv.get("event"), kv.get("when", "")[:7], " ".join(kv.get("what", "").lower().split()[:4]))
        m = merged.setdefault(key, {"kv": kv, "leads": []})
        m["leads"].append(l)
        if len(kv.get("what", "")) > len(m["kv"].get("what", "")):
            m["kv"] = {**m["kv"], "what": kv["what"]}
        if not m["kv"].get("where") and kv.get("where"):
            m["kv"] = {**m["kv"], "where": kv["where"]}
    kinds = {k[0] for k in merged}
    if kinds & {"conviction", "sentence"}:
        status = "Convicted (per the matched official and news sources below)."
    elif "acquittal" in kinds:
        status = "Charges dropped or acquitted on at least one matter (see below)."
    elif kinds & {"charge", "plea", "trial"}:
        status = "Charged; no conviction found in the sources searched. Presumed innocent."
    elif "arrest" in kinds:
        status = "Arrest reported; no charge outcome found in the sources searched. Presumed innocent."
    elif "wanted" in kinds:
        status = "Wanted (public notice). Not a conviction."
    elif pending:
        kinds_p = sorted({kv.get("event") for _, kv in pending})
        status = (f"Matched but unverified: {len(pending)} record event(s) ({', '.join(EVENT_LABEL.get(k, k) for k in kinds_p)}) "
                  "come from identity-matched sources but are not verified yet (one source each, or the source was not "
                  "fetched). See 'Matched but unverified' below; this is not a finding of no record.")
    else:
        status = "No matched record found in the sources searched. This does not prove there is no record."
    if tl["timeline"]:
        d, ev, _ = tl["timeline"][-1]
        status += f" Latest event: {EVENT_LABEL.get(ev, ev)} on {d.isoformat()}."
    return {"status": status, "merged": merged, "unconfirmed": unconf, "namesakes": namesake, "pending": pending,
            "possible": possible, "timeline": tl["timeline"], "plea_date": tl["plea"], "demoted": tl["demoted"],
            "ids": subject_identifiers(case), "verified_events": len(matched),
            "searched": bool(rows) or any(l.found_by.startswith("record") for l in case.leads.values())}


FUTURE_RE = re.compile(r"(?i)\b(faces?|facing|could (?:face|get|receive|serve)|will (?:be|face|serve|go)|would (?:face|serve|be)|"
                       r"may (?:face|be|serve)|might (?:face|be)|is expected to|expected to be|awaits?|awaiting|"
                       r"is scheduled to|pending|if convicted|potential(?:ly)?)\b")
DONE_VERB = {"arrest": "was arrested", "charge": "was charged", "plea": "pleaded", "conviction": "was convicted",
             "sentence": "was sentenced", "acquittal": "was acquitted or had charges dropped", "release": "was released",
             "trial": "stood trial", "appeal": "appealed", "wanted": "was the subject of a wanted notice"}


def resolved_timeline(dg: dict) -> list[str]:
    """One line per matched, verified fact event, oldest first, with the source's own words."""
    lines = []
    for d, ev, l in dg.get("timeline", []):
        lines.append(f"{d.isoformat()} — {EVENT_LABEL.get(ev, ev)}: {l.summary[:300]}")
    return lines


def plain_summary(case, dg: dict) -> str:
    """The timeline as one plain sentence (no LLM): past tense for everything that has happened."""
    seen, parts = set(), []
    for d, ev, l in dg.get("timeline", []):
        if (ev, d) in seen:
            continue
        seen.add((ev, d))
        what = re.search(r"\bsentenced (?:\w+ )?to ([^.;]{3,120})", l.summary) if ev == "sentence" else None
        parts.append(f"{DONE_VERB.get(ev, ev)} on {d.isoformat()}" + (f" (to {what.group(1).strip()})" if what else ""))
    if not parts:
        return ""
    return f"Per the matched, verified sources, {case.subject['name']} " + "; ".join(parts) + "."


def timeline_summary(case, llm, dg: dict) -> tuple[str, str]:
    """Bug 6: the LLM gets the RESOLVED timeline (latest event wins), not loose quotes, and must use the past tense
    for events that already happened. A summary that still uses future or conditional wording about them (or names
    a protected person) is rejected; the plain-code timeline sentence is used instead."""
    lines = resolved_timeline(dg)
    if not lines:
        return "Summary", plain_summary(case, dg)
    d, ev, _ = dg["timeline"][-1]
    sys_p = ("You write a factual summary for a case file. Use ONLY the timeline given. Every event in it has "
             "ALREADY HAPPENED: write in the past tense. Never use future or conditional wording (faces, facing, "
             "could, would, will, may, might, expected to, pending, if convicted) about these events. The LAST "
             f"event is the current status: {EVENT_LABEL.get(ev, ev)} on {d.isoformat()}. Do not name children, "
             "relatives or witnesses. No addresses, phone numbers or emails. At most 80 words.")
    user = "Resolved timeline (oldest first; the latest event wins):\n" + "\n".join(lines)
    try:
        out = " ".join(llm.chat(sys_p, user).split())
    except Exception:
        out = ""
    out = re.sub(r"(?s)<think>.*?</think>", "", out).strip()
    words = out.split()
    out = " ".join(words[:90])
    if out and not FUTURE_RE.search(out) and case.redact_output(out) == out:
        return "Summary (local LLM, from the resolved timeline only)", out
    why = ("it used future or conditional wording for events that already happened" if out and FUTURE_RE.search(out)
           else "it named a protected person" if out else "the local LLM gave no answer")
    return f"Summary (plain code from the resolved timeline; the local LLM text was rejected: {why})", plain_summary(case, dg)


FACT_PAIR_RE = re.compile(r"fact=([a-z_]+); value=([^;|]+)")
FACT_ORDER = ["case_numbers", "courts", "judges", "prosecutors", "prosecutor_offices", "agencies", "charges", "sentence",
              "sentence_terms", "facilities", "custody_state", "dob"]


def case_fact_rows(case) -> list[dict]:
    """U2/U5: the case facts as the sources state them (never the command-line input): one row per fact value,
    {key, label, value, verified, leads}. A fact is verified only when its lead is (two independent sources)."""
    rows = {}
    for l in sorted(case.leads.values(), key=lambda x: x.lead_id):
        if l.found_by not in ("record:fact", "record:event") or l.status in ("not-subject", "dead", "namesake?"):
            continue
        for key, val in FACT_PAIR_RE.findall(l.notes or ""):
            val = val.strip()
            k = (key, identity.fact_sig(key, val))
            r = rows.setdefault(k, {"key": key, "label": FACT_LABEL.get(key, key), "value": val, "verified": False,
                                    "leads": []})
            r["leads"].append(l)
            r["verified"] = r["verified"] or l.status == "verified"
    order = {k: i for i, k in enumerate(FACT_ORDER)}
    return sorted(rows.values(), key=lambda r: (order.get(r["key"], 99), not r["verified"], r["value"]))


def _fact_lines(case) -> list[str]:
    rows = case_fact_rows(case)
    L = ["## Case facts", "",
         "Stated by identity-matched sources (never taken from the command line). **verified** = two or more "
         "independent sources state it.", ""]
    if not rows:
        return L + ["_No case facts stated by matched sources yet._", ""]
    L += ["| Fact | Value | Status | Sources |", "|---|---|---|---|"]
    for r in rows:
        srcs = "; ".join(f"[{l.source_tier} {registered_domain(l.source_url)}]({l.source_url})" for l in r["leads"][:3])
        L.append(f"| {r['label']} | {r['value']} | {'verified' if r['verified'] else 'one source, not verified'} | {srcs} |")
    return L + [""]


def write_sheet(case, llm=None):
    name = case.subject["name"]
    dg = record_digest(case)
    ids, merged, unconf, status = dg["ids"], dg["merged"], dg["unconfirmed"], dg["status"]
    have_ids = [k for k, v in (("date of birth / age", ids["born"] or ids["birth_year"] or ids["age_range"]),
                               ("location", ids["loc"]), ("case number", ids.get("case_numbers"))) if v]
    import discover
    gone = discover.unavailable_note(case)
    blocked = (["**Sources blocked or unavailable during this search** (results from them are missing; run again "
                "later):", ""] + [f"- {g}" for g in gone] + [""]) if gone else []
    L = [f"# Criminal-record sheet: {name}", "", *blocked,
         f"Generated {now_iso()} by LeadChain. Aliases: {', '.join(case.subject.get('aliases', [])) or 'none'}. "
         f"Identifiers used to rule out namesakes: {', '.join(have_ids) or 'none (add --dob or --age-range and --location)'}.", "",
         f"**Status:** {status}", "",
         *([f"**{verification_alarm(case)}**", ""] if verification_alarm(case) else []),
         "A source is counted only if it names this person in full and at least two strong anchors agree "
         "(exact date of birth, exact age at the source's date, the case's city / county / court, case number or judge, "
         "custody facility, known sentence). Record facts come from court, government and established news "
         "sources only. Juvenile records are excluded.", ""]
    review = case.meta.get("redact_review") or []
    if review:
        L += [f"_Redaction review: {len(review)} sentence(s) use the subject's surname where it may mean a protected "
              f"person; the surname was kept. See case.json → redact_review._", ""]
    L += _fact_lines(case)
    L += ["## Record events", ""]
    if merged:
        L += ["| When | Event | What | Where | Sources |", "|---|---|---|---|---|"]
        for (ev, _, _), m in merged.items():
            kv = m["kv"]
            srcs = "; ".join(f"[{l.source_tier} {registered_domain(l.source_url)}]({l.source_url})" for l in m["leads"][:4])
            L.append(f"| {kv.get('when') or 'date not stated'} | {EVENT_LABEL.get(ev, ev)} | {kv.get('what') or '—'} | "
                     f"{kv.get('where') or '—'} | {srcs} |")
    else:
        L.append("_No matched, verified events._")
    L += ["", "## Why and how, in the sources' words", ""]
    for (ev, _, _), m in list(merged.items())[:15]:
        l = m["leads"][0]
        L.append(f"- **{EVENT_LABEL.get(ev, ev)}**: “{l.summary}” ({l.source_tier}, <{l.source_url}>)")
    if llm is not None and getattr(llm, "enabled", False) and merged:
        label, summary = timeline_summary(case, llm, dg)
        L += ["", f"{label}: {summary}"]
    photos = [l for l in case.leads.values() if l.found_by == "record:photo"]
    L += ["", "## Photos", ""]
    for p in photos:
        kv = dict(x.split("=", 1) for x in p.notes.split("; ") if "=" in x)
        L.append(f"- ![{p.lead_id}]({kv.get('file', '')}) {p.summary} — {kv.get('identity', '')} identity. "
                 f"**Rights:** {kv.get('license', 'unknown')} Source page: <{p.source_url}>")
    if not photos:
        L.append("_No photos found on official, news or aggregator pages._")
    agg = [l for l in case.leads.values() if l.found_by == "record:aggregator"]
    L += ["", "## Mugshot aggregator listings (T4: unconfirmed, do not publish)", ""]
    for a in agg:
        L.append(f"- {a.summary} <{a.source_url}> — {a.notes.split('|')[-1].strip()}")
        for c in case.children(a.lead_id):
            if c.found_by == "record:confirm":
                L.append(f"  - {c.summary}")
    if not agg:
        L.append("_None found._")
    L += ["", "## Possible or future events (not facts)", "",
          "The source says the event could happen, was scheduled, or the page was published before the guilty plea. "
          "Never counted as a record event.", ""]
    for l, kv in dg["possible"][:30]:
        why = re.search(r"demoted=([^;|]+)", l.notes)
        L.append(f"- {event_label(kv)}: “{l.summary[:200]}” ({l.source_tier}, {l.status}"
                 f"{'; ' + why.group(1).strip() if why else ''}) <{l.source_url}>")
    if not dg["possible"]:
        L.append("_None._")
    L += ["", "## Matched but unverified (matched to the subject, not yet verified)", ""]
    for l, kv in dg["pending"][:30]:
        L.append(f"- {EVENT_LABEL.get(kv.get('event'), kv.get('event'))}: “{l.summary[:200]}” "
                 f"({l.source_tier}, {l.status}) <{l.source_url}>")
    if not dg["pending"]:
        L.append("_None._")
    L += ["", "## Possible namesakes (not this person)", "",
          "Same name, but fewer than two strong anchors agree. Not counted.", ""]
    for l, kv in dg["namesakes"][:30]:
        L.append(f"- {EVENT_LABEL.get(kv.get('event'), kv.get('event'))}: “{l.summary[:200]}” "
                 f"({l.source_tier}, identity {kv.get('identity') or 'not checked'}) <{l.source_url}>")
    others = [l for l in case.leads.values() if l.status == "namesake?" and l.found_by != "record:event"]
    for l in sorted(others, key=lambda x: x.lead_id)[:30]:
        L.append(f"- {l.summary[:200]} ({l.source_tier}, {l.found_by}) <{l.source_url}>")
    if not dg["namesakes"] and not others:
        L.append("_None._")
    import report as _report
    L += ["", "## Namesakes – not the subject (rejected)", "",
          "Same name, but a hard contradiction (another date of birth or state, federal vs state custody, released vs "
          "life sentence) shows a different person. Kept for the record with the reason; never counted.", ""]
    L += _report.rejected_lines(case, 40)
    L += ["", "## All sources (proof)", "", "| Lead | Tier | Source | Saved copy | SHA-256 | Fetched |", "|---|---|---|---|---|---|"]
    rec_ids = {l.lead_id for l in case.leads.values() if l.found_by.startswith("record") or l.found_by in
               ("courtlistener", "doj", "fbi", "interpol", "un-sanctions", "uk-caselaw")}
    seen = set()
    for e in case.evidence:
        if e.lead_id in rec_ids and e.raw_sha256 and (e.url, e.raw_sha256) not in seen:
            seen.add((e.url, e.raw_sha256))
            L.append(f"| {e.lead_id} | {e.tier} | <{e.url}> | `{e.raw_file}` | `{e.raw_sha256[:16]}` | {e.fetched_at} |")
    links = [l for l in case.leads.values() if l.found_by == "records:links"]
    L += ["", "## Not searchable automatically: check by hand", ""]
    L += [f"- {l.summary.replace('Check by hand: ', '')} <{l.source_url}>" for l in links] or ["_None._"]
    role = suggest_role(case)
    if role and case.subject.get("role") not in ("charged", "convicted"):
        L += ["", f"> The matched, verified sources show this person was **{role}**. To allow a full digital footprint, run "
                  f"`./lc set-role {case.slug} {role}` after checking the events above."]
    return safe_write(case.dir / "record.md", case.redact_output("\n".join(L) + "\n"))
