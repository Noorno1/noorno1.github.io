"""Identity verification: is this source about THIS person, or a namesake?

A source counts as MATCHED only when it names the subject in full AND at least
TWO different strong anchors agree:
  * exact date of birth,
  * exact age at the source's date (an undated age can only rule a source out),
  * jurisdiction: city / county / court of the known case (a state alone is weak),
  * a known case number (2018CR2003 and 18CR2003 are the same number) or the judge,
  * the known custody facility,
  * the known sentence (e.g. life without parole),
  * the known employer.
Name plus one anchor, or plus weak evidence only (birth year, approximate age,
state), is "namesake?" (a POSSIBLE namesake): never matched.

A HARD CONTRADICTION rejects the source as "mismatch" (shown in reports as
"namesake – not the subject", with the reason): a different date of birth or
birth year, an impossible age, a different middle initial, the person placed in
another US state, federal custody when the subject is in state custody, a
release when the subject is serving life without parole.

Case facts come from the case (`--court`, `--judge`, `--facility`, `--custody`,
`--sentence`, `--case-number`) and are learned from identity-matched official
and news pages (case.meta["case_facts"]).

Plain code only: no LLM, no face matching.
"""
from __future__ import annotations

import re
from datetime import date, datetime

from intl import fold

US_STATES = {
    "alabama": ("AL", "Ala."), "alaska": ("AK", "Alaska"), "arizona": ("AZ", "Ariz."), "arkansas": ("AR", "Ark."),
    "california": ("CA", "Calif."), "colorado": ("CO", "Colo."), "connecticut": ("CT", "Conn."),
    "delaware": ("DE", "Del."), "district of columbia": ("DC", "D.C."), "florida": ("FL", "Fla."),
    "georgia": ("GA", "Ga."), "hawaii": ("HI", "Hawaii"), "idaho": ("ID", "Idaho"), "illinois": ("IL", "Ill."),
    "indiana": ("IN", "Ind."), "iowa": ("IA", "Iowa"), "kansas": ("KS", "Kan."), "kentucky": ("KY", "Ky."),
    "louisiana": ("LA", "La."), "maine": ("ME", "Maine"), "maryland": ("MD", "Md."), "massachusetts": ("MA", "Mass."),
    "michigan": ("MI", "Mich."), "minnesota": ("MN", "Minn."), "mississippi": ("MS", "Miss."),
    "missouri": ("MO", "Mo."), "montana": ("MT", "Mont."), "nebraska": ("NE", "Neb."), "nevada": ("NV", "Nev."),
    "new hampshire": ("NH", "N.H."), "new jersey": ("NJ", "N.J."), "new mexico": ("NM", "N.M."),
    "new york": ("NY", "N.Y."), "north carolina": ("NC", "N.C."), "north dakota": ("ND", "N.D."),
    "ohio": ("OH", "Ohio"), "oklahoma": ("OK", "Okla."), "oregon": ("OR", "Ore."), "pennsylvania": ("PA", "Pa."),
    "rhode island": ("RI", "R.I."), "south carolina": ("SC", "S.C."), "south dakota": ("SD", "S.D."),
    "tennessee": ("TN", "Tenn."), "texas": ("TX", "Texas"), "utah": ("UT", "Utah"), "vermont": ("VT", "Vt."),
    "virginia": ("VA", "Va."), "washington": ("WA", "Wash."), "west virginia": ("WV", "W.Va."),
    "wisconsin": ("WI", "Wis."), "wyoming": ("WY", "Wyo."),
}
CODE_TO_STATE = {v[0]: k for k, v in US_STATES.items()}
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
_MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|" \
       r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"


def parse_dob(s: str) -> date | None:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%B %d, %Y", "%d %B %Y"):
        try:
            return datetime.strptime((s or "").strip(), fmt).date()
        except ValueError:
            pass
    return None


def state_of(location: str) -> str | None:
    """US state code named in a free-text location ("Frederick, Colorado" -> "CO")."""
    loc = fold(location or "")
    for name, (code, _) in sorted(US_STATES.items(), key=lambda kv: -len(kv[0])):
        if re.search(r"\b" + re.escape(name) + r"\b", loc):
            if name == "virginia" and "west virginia" in loc:
                continue
            return code
    m = re.search(r",\s*([A-Z]{2})\b", location or "")
    if m and m.group(1) in CODE_TO_STATE:
        return m.group(1)
    return None


def subject_identifiers(case) -> dict:
    s = case.subject
    loc = s.get("location", "") or ""
    tokens = []
    for t in re.split(r"[,/;]", loc):
        t = fold(t).strip()
        if len(t) > 2 and t not in ("usa", "us", "united states", "uk", "united kingdom"):
            tokens.append(t)
    st = state_of(loc)
    if st:
        name = CODE_TO_STATE[st]
        tokens = [t for t in tokens if t != name]
        tokens.append(name)
    born = parse_dob(s.get("dob", ""))
    age_range = None
    m = re.match(r"\s*(\d{1,3})\s*[-–]\s*(\d{1,3})\s*$", s.get("age_range", "") or "")
    if m:
        age_range = (int(m.group(1)), int(m.group(2)))
    year = born.year if born else (int(s["dob"].strip()) if re.fullmatch(r"\s*\d{4}\s*", s.get("dob", "") or "") else None)
    facts = (getattr(case, "meta", None) or {}).get("case_facts") or {}
    cases = list(dict.fromkeys([x for x in (s.get("case_numbers") or []) if x] + list(facts.get("case_numbers", []))))
    courts = [x for x in [s.get("court", "")] + list(facts.get("courts", [])) if x]
    juris = [t for t in tokens if t != (CODE_TO_STATE.get(st) if st else None)]
    for c in courts:
        c = fold(c)
        juris.append(c)
        m = re.search(r"\b([a-z][a-z'.-]+(?: [a-z][a-z'.-]+)?) county\b", c)
        if m:
            juris.append(m.group(1) + " county")
    facilities = [fold(x) for x in [s.get("facility", "")] + list(facts.get("facilities", [])) if x]
    judges = [fold(x).split()[-1] for x in [s.get("judge", "")] + list(facts.get("judges", [])) if x and x.split()]
    custody = (s.get("custody") or facts.get("custody") or "").lower()
    cstate = s.get("custody_state") or facts.get("custody_state") or ""
    cstate = cstate if cstate in CODE_TO_STATE else (state_of(cstate) or "")
    sentence = fold(s.get("sentence") or facts.get("sentence") or "")
    employer = fold(s.get("employer") or "")
    return {"names": [s["name"]] + list(s.get("aliases", [])), "loc": tokens, "state": st, "born": born,
            "birth_year": year, "age_range": age_range, "dob_text": s.get("dob", ""), "case_numbers": cases,
            "jurisdiction": list(dict.fromkeys(j for j in juris if len(j) > 2)), "facilities": facilities,
            "judges": [j for j in dict.fromkeys(judges) if len(j) > 2], "custody": custody,
            "custody_state": cstate, "sentence": sentence,
            "life": bool(re.search(r"\blife\b", sentence)), "employer": employer if len(employer) > 2 else ""}


def age_on(born: date, when: date) -> int:
    return when.year - born.year - ((when.month, when.day) < (born.month, born.day))


# ---------------------------------------------------------------- name
def _name_parts(name: str) -> tuple[str, list[str], str] | None:
    parts = [p for p in re.split(r"\s+", fold(name).replace(".", " ").strip()) if p]
    if len(parts) < 2:
        return None
    return parts[0], parts[1:-1], parts[-1]


def name_spans(text: str, names: list[str]) -> tuple[list[tuple[int, int]], set[str], set[str]]:
    """Full-name occurrences: First [middle...] Last or Last, First. Returns (spans, middles seen, wanted middles)."""
    t = fold(text)
    spans, seen, wanted = [], set(), set()
    for n in names:
        p = _name_parts(n)
        if not p:
            continue
        first, middles, last = p
        wanted |= {m[0] for m in middles}
        # a middle word is an initial ("j." / "j") or a name with no full stop after it: "watts. christopher watts"
        # (a sentence end, then the name again) is two mentions, not a middle name "watts"
        own = "|".join(re.escape(x) for x in {first, last})
        rx = re.compile(r"\b" + re.escape(first) + r"((?:\s+(?!(?:and|or|of|the|was|is|to|de|van|von|" + own +
                        r")\b)(?:[a-z]\.?|[a-z][a-z'-]+)(?![\w.])){0,2})\s+" + re.escape(last) + r"\b")
        for m in rx.finditer(t):
            mid = [w.strip(".") for w in m.group(1).split()]
            if len(mid) == 1 and len(mid[0]) == 1:  # a middle initial: "Christopher J. Watts"
                seen.add(mid[0])
            elif mid:  # a middle name: "Christopher Lee Watts"
                seen.add(mid[0][0])
            spans.append(m.span())
        # "Christopher and Shanann Watts": a couple sharing the surname still names him in full
        for m in re.finditer(r"\b" + re.escape(first) + r"\s+(?:and|&)\s+[a-z'-]+\s+" + re.escape(last) + r"\b", t):
            spans.append(m.span())
        for m in re.finditer(r"\b" + re.escape(last) + r",\s+" + re.escape(first) + r"\b", t):
            spans.append(m.span())
        # written as one word: "#ChrisWatts", "Chris_Watts" (tags, handles, URLs pasted into text)
        for m in re.finditer(r"(?<![a-z])" + re.escape(first) + r"[-_.]?" + re.escape(last) + r"(?![a-z])", t):
            spans.append(m.span())
    return sorted(set(spans)), seen, wanted


def surname_spans(text: str, names: list[str]) -> list[tuple[int, int]]:
    """Occurrences of the surname alone ('Watts pleaded guilty'), for pages that never give the name in full."""
    t = fold(text)
    out = []
    for last in {p[2] for p in (_name_parts(n) for n in names) if p}:
        out += [m.span() for m in re.finditer(r"\b" + re.escape(last) + r"\b", t)]
    return sorted(set(out))


def _positive_anchors(ids, text: str, record: dict | None = None) -> list[str]:
    """Strong anchors stated anywhere on the page (no name-adjacent age or placement checks)."""
    t = fold(text)
    out = []
    if dob_evidence(ids, text)[0] == "date of birth":
        out.append("date of birth")
    if jurisdiction_in(ids, text):
        out.append("location")
    if case_number_in(ids, text):
        out.append("case number")
    if judge_in(ids, text):
        out.append("judge")
    if facility_in(ids, text) or (facility_in(ids, record.get("facility", "")) if record else None):
        out.append("facility")
    if sentence_in(ids, text):
        out.append("known sentence")
    if ids.get("employer") and _has(t, ids["employer"]):
        out.append("employer")
    return out


def short_name_verdict(ids, text: str) -> tuple[str, list[str]] | None:
    """A page that names the subject only by surname (or a short name) still counts when it also states at least one
    strong anchor: 'namesake?' with one anchor, 'matched' with two. A different date of birth still rejects it."""
    if not surname_spans(text, ids["names"]):
        return None
    agree, contra = dob_evidence(ids, text)
    anchors = _positive_anchors(ids, text)
    if not anchors:
        return None
    reasons = ["short name only (surname)"]
    if contra:
        return "mismatch", reasons + [contra]
    if len(anchors) >= 2:
        return "matched", reasons + anchors
    return "namesake?", reasons + anchors + [f"only one anchor ({anchors[0]}); two are needed"]


# ---------------------------------------------------------------- dates of birth and ages
def _date_patterns(d: date) -> list[str]:
    mon = MONTHS[d.month - 1]
    short = mon[:3]
    return [rf"\b{d.year}-{d.month:02d}-{d.day:02d}\b",
            rf"\b0?{d.month}/0?{d.day}/{d.year}\b", rf"\b0?{d.day}/0?{d.month}/{d.year}\b",
            rf"\b0?{d.day}\.0?{d.month}\.{d.year}\b",
            rf"\b(?:{mon}|{short}\.?)\s+0?{d.day}(?:st|nd|rd|th)?,?\s+{d.year}\b",
            rf"\b0?{d.day}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{mon}|{short}\.?),?\s+{d.year}\b"]


BORN_RE = re.compile(r"\b(?:born|b\.|date of birth|dob)[:\s(]+(?:on\s+|in\s+)?"
                     r"((?:" + _MON + r"\s+\d{1,2}(?:st|nd|rd|th)?,?\s+)?(?:\d{1,2}(?:st|nd|rd|th)?\s+" + _MON +
                     r",?\s+)?\d{4}|\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})")


def dob_evidence(ids, text: str) -> tuple[str | None, str | None]:
    """Returns (agree, contradict): a reason string for each that applies."""
    t = fold(text)
    if ids["born"] and any(re.search(p, t) for p in _date_patterns(ids["born"])):
        return "date of birth", None
    year = ids["birth_year"]
    if not year:
        return None, None
    found = [m.group(1) for m in BORN_RE.finditer(t)]
    years = [int(re.search(r"\d{4}", x).group(0)) for x in found]
    if year in years:
        return "birth year", None
    if years and all(abs(y - year) > 1 for y in years):
        return None, f"born {years[0]}, not {year}"
    return None, None


def ages_near_name(text: str, spans: list[tuple[int, int]], names: list[str]) -> list[int]:
    """Ages attached to the subject's name: "Name, 33,", "Name (33)", "33-year-old Name"."""
    t = fold(text)
    out = []
    for a, b in spans:
        m = re.match(r"\s*(?:,\s*|\()(\d{1,2})\s*[,)]", t[b:b + 12])
        if m:
            out.append(int(m.group(1)))
        m = re.search(r"\b(\d{1,2})[- ]year[- ]old\s+(?:[a-z]+\s+){0,3}$", t[max(0, a - 50):a])
        if m:
            out.append(int(m.group(1)))
    for n in names:
        p = _name_parts(n)
        if p and spans:  # surname-only references after the full name appeared: "Watts, 33,"
            for m in re.finditer(r"\b" + re.escape(p[2]) + r",\s(\d{2}),", t[spans[0][0]:]):
                out.append(int(m.group(1)))
    return out


# retest 5, F5: the date a run counts as "today" (ages now, undated pages). A lookup fixes it at its start
# (case.meta["run_date"]); a replay of that lookup uses the same date, so it decides the same way.
RUN_DATE: date | None = None


def today() -> date:
    return RUN_DATE or date.today()


def age_fits(ids, age: int, when: date | None) -> bool | None:
    """True/False when it can be decided; None when it cannot (undated and plausible)."""
    today = globals()["today"]()
    if ids["born"]:
        if when:
            return abs(age_on(ids["born"], when) - age) <= 1
        return False if age > age_on(ids["born"], today) + 1 else None  # undated: can only refute
    if ids["birth_year"]:
        if when:
            return abs((when.year - ids["birth_year"]) - age) <= 1
        return False if age > today.year - ids["birth_year"] + 1 else None
    if ids["age_range"]:
        lo, hi = ids["age_range"]
        return False if age > hi + 1 else None
    return None


def current_age_fits(ids, age: int) -> bool | None:
    """For sources that state the age NOW (e.g. the BOP inmate locator): DOB-now ±1."""
    today = globals()["today"]()
    if ids["born"]:
        return abs(age_on(ids["born"], today) - age) <= 1
    if ids["birth_year"]:
        return abs(today.year - ids["birth_year"] - age) <= 1
    if ids["age_range"]:
        lo, hi = ids["age_range"]
        return lo - 1 <= age <= hi + 1
    return None


# ---------------------------------------------------------------- location and case numbers
def location_evidence(ids, text: str) -> tuple[bool, bool]:
    """(agrees, disagrees). Disagrees = names other US states but not the subject's."""
    t = fold(text)
    agrees = any(tok and re.search(r"\b" + re.escape(tok) + r"\b", t) for tok in ids["loc"])
    if not agrees and ids["state"]:
        abbr = US_STATES[CODE_TO_STATE[ids["state"]]][1].lower()
        if "." in abbr and re.search(r"(?<![a-z])" + re.escape(abbr), t):
            agrees = True
    disagrees = False
    if ids["state"] and not agrees:
        others = [n for n in US_STATES if n != CODE_TO_STATE[ids["state"]] and re.search(r"\b" + re.escape(n) + r"\b", t)]
        disagrees = bool(others)
    return agrees, disagrees


def _norm_case(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(s))


# state trial courts: 18CR2003, 2018-CR-2003, 2009CF009771AMB (the clerk's suffix after the number is allowed)
CASE_NO_RE = re.compile(r"(?i)\b((?:19|20)?\d{2})\s?-?\s?(CR|CF|CV|DR|JD|JV|F|M|CM|CRF)\s?-?\s?0*(\d{2,7})(?!\d)")
# U1 (bench): other common US forms, generic (no state or case is named here)
FED_CASE_RE = re.compile(r"(?i)\b\d:(\d{2})-(cv|cr|mj|mc)-0*(\d{2,6})\b")            # federal: 9:20-cv-80000
COUNTY_CASE_RE = re.compile(r"(?i)\b(CR|CV|CF)(\d{2})-((?:19|20)?\d{2})-0*(\d{1,7})\b")  # county-coded: CR29-22-2805
DCA_CASE_RE = re.compile(r"(?i)\b([1-6])D((?:19|20)?\d{2})-0*(\d{1,5})\b")              # district court of appeal: 4D11-3567
SCOTUS_CASE_RE = re.compile(r"(?i)\b(\d{2})-(\d{1,5})\b")                                # U.S. Supreme Court: No. 19-7040
SCOTUS_CTX_RE = re.compile(r"(?i)supreme court of the united states|u\.\s?s\. supreme court|\bsupreme court\b|"
                           r"certiorari|\bcert\.?\b")
SCOTUS_TAG = " (U.S. Supreme Court)"
_CASE_FORMS = [  # (regex, key) in priority order: an earlier form's span wins over a later one
    (FED_CASE_RE, lambda m: (m.group(1), "fed" + m.group(2).lower(), int(m.group(3)))),
    (COUNTY_CASE_RE, lambda m: (m.group(3)[-2:], f"{m.group(1).lower()}{m.group(2)}", int(m.group(4)))),
    (DCA_CASE_RE, lambda m: (m.group(2)[-2:], f"{m.group(1)}dca", int(m.group(3)))),
    (CASE_NO_RE, lambda m: (m.group(1)[-2:], m.group(2).lower(), int(m.group(3)))),
    (SCOTUS_CASE_RE, lambda m: (m.group(1), "us", int(m.group(2)))),
]


def case_numbers_in(text: str) -> list[tuple]:
    """Every case number in text, as (match, key). A bare 'NN-NNNN' counts only as a U.S. Supreme Court docket
    number, and only with 'Supreme Court' / 'certiorari' just before it (or the value's own tag)."""
    text = text or ""
    out, taken = [], []
    for rx, keyf in _CASE_FORMS:
        for m in rx.finditer(text):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            if rx is SCOTUS_CASE_RE:
                before = text[max(0, m.start() - 160):m.start()]
                if not (SCOTUS_CTX_RE.search(before) or text[m.end():].startswith(SCOTUS_TAG)):
                    continue
                if not re.search(r"(?i)(?:no\.?|docket|number|case|#)\s*$", before) and not text[m.end():].startswith(SCOTUS_TAG):
                    continue
            taken.append((m.start(), m.end()))
            out.append((m, keyf(m)))
    out.sort(key=lambda x: x[0].start())
    return out


def case_key(s: str) -> tuple | None:
    """Normalised case number: '2018CR2003', '18CR2003' and '18-CR-2003' all give ('18', 'cr', 2003); the other
    forms give ('22', 'cr29', 2805), ('11', '4dca', 3567), ('20', 'fedcv', 80000), ('19', 'us', 7040)."""
    found = case_numbers_in(s or "")
    return found[0][1] if found else None


def case_court(key: tuple | None) -> str:
    """Which kind of court a case key belongs to: 'state', 'county-coded', 'appeal', 'federal', 'scotus'."""
    if not key:
        return ""
    kind = key[1]
    return ("scotus" if kind == "us" else "federal" if kind.startswith("fed") else "appeal" if kind.endswith("dca")
            else "county-coded" if re.fullmatch(r"(cr|cv|cf)\d{2}", kind) else "state")


def case_number_in(ids, text: str) -> bool:
    if not ids["case_numbers"]:
        return False
    t = _norm_case(text)
    if any(len(_norm_case(c.replace(SCOTUS_TAG, ""))) >= 7 and _norm_case(c.replace(SCOTUS_TAG, "")) in t
           and case_court(case_key(c)) != "scotus" for c in ids["case_numbers"]):
        return True
    want = {k for k in (case_key(c) for c in ids["case_numbers"]) if k}
    return bool(want & {k for _, k in case_numbers_in(text)})


def _has(t: str, term: str) -> bool:
    return bool(term) and re.search(r"\b" + re.escape(term) + r"\b", t) is not None


def jurisdiction_in(ids, text: str) -> str | None:
    t = fold(text)
    return next((j for j in ids.get("jurisdiction", []) if _has(t, j)), None)


def facility_in(ids, text: str) -> str | None:
    t = fold(text)
    for f in ids.get("facilities", []):
        short = re.sub(r"\s+(institution|facility|center|centre)$", "", f)
        if _has(t, f) or (len(short) > 8 and _has(t, short)):
            return f
    return None


def judge_in(ids, text: str) -> str | None:
    t = fold(text)
    return next((j for j in ids.get("judges", []) if re.search(r"\bjudge\s+(?:[a-z.]+\s+){0,2}" + re.escape(j) + r"\b", t)), None)


def sentence_in(ids, text: str) -> bool:
    """The known sentence, stated as a fact (not "could face life")."""
    if not ids.get("sentence"):
        return False
    t = fold(text)
    num = re.search(r"\b(two|three|four|five|six|seven|eight|nine|ten|\d+)\s+(?:consecutive\s+|concurrent\s+)?life", ids["sentence"])
    if num:
        return re.search(r"\b" + num.group(1) + r"\s+(?:\w+\s+){0,2}life\s+(?:sentences|terms)", t) is not None
    if ids.get("life"):
        return re.search(r"\bsentenced\s+(?:\w+\s+){0,3}to\s+(?:\w+\s+){0,3}life\b|"
                         r"\bserving\s+(?:\w+\s+){0,3}life\b", t) is not None
    return _has(t, ids["sentence"])


def placed_elsewhere(ids, text: str, spans) -> str | None:
    """A US state attached to the subject's name ("Name, 33, of Toledo, Ohio" / "an Ohio man, Name") that is
    neither the subject's state nor the state they are held in. Returns the state's name."""
    if not ids.get("state"):
        return None
    ok = {ids["state"], ids.get("custody_state") or ""}
    t = fold(text)
    for a, b in spans:
        cands = []
        m = re.match(r"\s*(?:,\s*\d{1,2}\s*)?,?\s*(?:of|from)\s+([^.;()]{2,40})", t[b:b + 60])
        if m:
            cands.append(m.group(1))
        m = re.search(r"\b([a-z]+(?: [a-z]+)?) (?:man|woman|resident|native)\s*,?\s*$", t[max(0, a - 40):a])
        if m:
            cands.append(m.group(1))
        for c in cands:
            st = state_of(c)
            if st and st not in ok:
                return CODE_TO_STATE[st].title()
    return None


# places outside the US that put a same-named person somewhere else (retest 4, A2: Ontario namesakes)
FOREIGN = {
    "Canada": ["canada", "canadian", "ontario", "quebec", "british columbia", "alberta", "manitoba", "saskatchewan",
               "nova scotia", "new brunswick", "newfoundland", "toronto", "ottawa", "montreal", "vancouver", "calgary",
               "edmonton", "winnipeg", "st. catharines", "st catharines", "peterborough", "niagara", "brampton",
               "mississauga", "kitchener", "sudbury", "barrie", "oshawa", "kingston, ont", "hamilton, ont",
               "london, ont", "ont.", "b.c."],
    "the United Kingdom": ["england", "scotland", "wales", "united kingdom", "manchester", "birmingham, uk", "glasgow"],
    "Australia": ["australia", "new south wales", "queensland", "tasmania", "sydney", "melbourne", "brisbane"],
    "New Zealand": ["new zealand", "auckland", "wellington, nz", "christchurch"],
    "Ireland": ["republic of ireland", "dublin"],
    "South Africa": ["south africa", "johannesburg", "cape town"],
}
_NEWSPAPER = r"(?:post|times|daily|herald|sun|star|standard|examiner|journal|news|tribune|gazette)"


def _near(t: str, spans, width: int = 250) -> list[str]:
    return [t[max(0, a - width):b + width] for a, b in spans]


def placed_abroad(ids, text: str, spans) -> str | None:
    """A US subject's name next to a place in another country, on a page that never names the subject's own place
    ("Christopher Watts ... arrested in Peterborough, Ontario"). Returns the country."""
    if not ids.get("state") or location_evidence(ids, text)[0] or jurisdiction_in(ids, text):
        return None
    t = fold(text)
    for w in _near(t, spans):
        for country, places in FOREIGN.items():
            for pl in places:
                if re.search(r"(?<![a-z])" + re.escape(pl) + (r"(?![a-z])" if not pl.endswith(".") else ""), w) and \
                        not re.search(r"(?<![a-z])" + re.escape(pl) + r"\s+" + _NEWSPAPER + r"\b", w):
                    return country
    return None


# local papers whose name is their city (retest 5, F4: the Ottawa Sun notice about another Christopher Watts)
LOCAL_PAPER_CITY = {"ottawasun": ("Ottawa", "Canada"), "ottawacitizen": ("Ottawa", "Canada"),
                    "torontosun": ("Toronto", "Canada"), "torontostar": ("Toronto", "Canada"),
                    "thepeterboroughexaminer": ("Peterborough, Ontario", "Canada"),
                    "stcatharinesstandard": ("St. Catharines, Ontario", "Canada"),
                    "vancouversun": ("Vancouver", "Canada"), "calgaryherald": ("Calgary", "Canada"),
                    "calgarysun": ("Calgary", "Canada"), "edmontonjournal": ("Edmonton", "Canada"),
                    "edmontonsun": ("Edmonton", "Canada"), "winnipegfreepress": ("Winnipeg", "Canada"),
                    "winnipegsun": ("Winnipeg", "Canada"), "montrealgazette": ("Montreal", "Canada"),
                    "thespec": ("Hamilton, Ontario", "Canada"), "lfpress": ("London, Ontario", "Canada"),
                    "therecord": ("Kitchener, Ontario", "Canada"), "thestar": ("Toronto", "Canada")}
WORLD_PATH = re.compile(r"(?i)/(?:world|us|usa|us-news|international|u-s|america|global)(?:[-/]|$)")


def paper_abroad(ids, text: str, url: str) -> str | None:
    """A local paper of a foreign city, in a section that is not world/US news, on a page that never names the
    subject's own place or court: the same name belongs to someone there. Returns 'City, Country'."""
    if not url or not ids.get("state") or location_evidence(ids, text)[0] or jurisdiction_in(ids, text):
        return None
    from urllib.parse import urlparse
    u = urlparse(url)
    host = (u.hostname or "").lower().removeprefix("www.")
    label = host.split(".")[0]
    if label in LOCAL_PAPER_CITY and not WORLD_PATH.search(u.path):
        city, country = LOCAL_PAPER_CITY[label]
        return f"{city}, {country}"
    return None


def url_words(url: str) -> str:
    """The words of a URL's path ('…/high-risk-offender-christopher-watts-released' -> 'high risk offender
    christopher watts released'), so an unfetched hit can be judged on its address as well as its title."""
    from urllib.parse import unquote, urlparse
    path = unquote(urlparse(url or "").path)
    return " ".join(w for w in re.split(r"[/_\-.]+", path) if w and not re.fullmatch(r"\d+|html?|php|aspx?", w))


def other_state_near(ids, text: str, spans) -> str | None:
    """Another US state next to the subject's name on a page that never names the subject's state, location or
    court (and is not the state the subject is held in). Newspaper names ("New York Times") do not count."""
    if not ids.get("state") or location_evidence(ids, text)[0] or jurisdiction_in(ids, text):
        return None
    ok = {CODE_TO_STATE[ids["state"]], CODE_TO_STATE.get(ids.get("custody_state") or "", "")}
    t = fold(text)
    for w in _near(t, spans):
        for n in US_STATES:
            if n in ok:
                continue
            for m in re.finditer(r"\b" + re.escape(n) + r"\b", w):
                after = w[m.end():m.end() + 12]
                before = w[max(0, m.start() - 6):m.start()]
                if re.match(r"\s+" + _NEWSPAPER + r"\b", after) or (n == "virginia" and before.endswith("west ")):
                    continue
                return n.title()
    return None


AT_LARGE_RE = re.compile(r"\b(unlawfully at large|escaped (?:from|inmate|prisoner)|walked away from|on the run|"
                         r"prison escape|escapee)\b")
RELEASED_RE = re.compile(r"\b(released from (?:prison|jail|custody|federal custody)|was paroled|granted parole|"
                         r"walked free|freed from prison)\b")


_NUMWORD = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
            "ten": 10}
# a prison term for a named count: "48 years for unlawful termination of a pregnancy", "12 years for each of three
# counts of tampering with a deceased human body", "36 years (12 years each) for tampering ..."
TERM_RE = re.compile(r"(?i)\b(\d{1,3}|" + "|".join(_NUMWORD) + r")[- ]years?\b(?:\s+in prison)?(?:\s+each)?"
                     r"\s+(?:for|on)\s+(?:the\s+)?(?:each of\s+(?:the\s+)?(?:\w+\s+)?counts?\s+of\s+|(?:the\s+)?(?:\w+\s+)?counts?\s+of\s+)?"
                     r"((?:unlawful|first|second|third|tamper|murder|homicide|assault|kidnap|manslaughter|robbery|"
                     r"burglary|arson|rape|sexual|child|attempted)[a-z' -]{2,60}?)(?=\s*(?:[,.;:)(]|\band\b|$))")
CRIME_WORD_RE = re.compile(r"(?i)pregnan|tamper|murder|homicide|assault|kidnap|manslaughter|robbery|burglary|arson|"
                           r"rape|sexual|abuse")


# U2 (bench): who prosecuted, who investigated, and the charges with their counts. These are recorded facts, never
# identity anchors (subject_identifiers does not read them).
_PERSON = r"([A-Z][a-z]+(?:\s[A-Z]\.)?\s(?:Mc|Mac|O')?[A-Z][a-zA-Z'-]+)"
_PROS_TITLE = (r"(?:District Attorney|State Attorney|State's Attorney|Prosecuting Attorney|County Attorney|"
               r"Attorney General|U\.S\. Attorney|(?:[Ll]ead |[Cc]hief |[Dd]eputy |[Ss]enior |[Aa]ssistant )?"
               r"(?:[Dd]istrict [Aa]ttorney|[Pp]rosecutors?)|DA)")
PROSECUTOR_RE = re.compile(r"\b" + _PROS_TITLE + r",?\s+" + _PERSON + r"\b|\b" + _PERSON +
                           r",\s+(?:the\s+|a\s+)?(?:(?:[A-Z][\w.]+|county|state|district|chief|lead|deputy|assistant|senior|special|"
                           r"elected)\s+){0,4}(?:" + _PROS_TITLE + r"|prosecutor)\b(?!'s)")
PROS_OFFICE_RE = re.compile(r"\b((?:[A-Z0-9][\w.'-]*\s){1,5}(?:District Attorney|State Attorney|State's Attorney|"
                            r"Prosecuting Attorney|County Attorney|Attorney General|U\.S\. Attorney)['’]?s Office)\b")
AGENCY_RE = re.compile(r"\b((?:[A-Z][\w.'-]+\s){1,4}(?:Police Department|Sheriff['’]?s Office|Sheriff['’]?s Department|"
                       r"Bureau of Investigation|State Police|Highway Patrol|Department of Law Enforcement|Police)|"
                       r"Federal Bureau of Investigation|FBI|U\.S\. Marshals Service)\b")
INVESTIGATE_RE = re.compile(r"(?i)investigat|detective|\bagents?\b|arrest|search warrant|task force|interview|"
                            r"interrogat|\bevidence\b|led the|polygraph")
_LEAD_WORDS = {"The", "A", "An", "After", "When", "Then", "But", "And", "On", "In", "At", "By", "With", "Both", "From",
               "Investigators", "Detectives", "Agents", "Officers", "While", "Later", "Local", "Former"}
_NOT_PERSON = {"County", "Office", "Court", "District", "State", "Department", "Police", "Attorney", "General", "City"}
_COUNT = r"(\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_CNUM = {**_NUMWORD, "eleven": 11, "twelve": 12}
_CRIME = (r"((?:(?:first|second|third)[- ]degree\s+)?(?:attempted\s+|criminal\s+)?(?:solicitation\s+(?:of|to commit)\s+"
          r"(?:(?:first|second|third)[- ]degree\s+)?)?[a-z][a-z' -]{3,60}?)")
CHARGE_COUNT_RE = re.compile(r"(?i)\b" + _COUNT + r"\s+(?:additional\s+|separate\s+|felony\s+)?counts?\s+of\s+" + _CRIME +
                             r"(?=\s*(?:[,.;:)(]|\band\b|\bin\b|\bfor\b|\bagainst\b|$))")
CHARGE_PLAIN_RE = re.compile(r"(?i)\b(?:charged with|convicted of|found guilty of|pleaded guilty to|pled guilty to|"
                             r"indicted (?:on charges of|for|on))\s+((?:(?:first|second|third)[- ]degree\s+)?"
                             r"(?:attempted\s+)?(?:solicitation\s+(?:of|to commit)\s+(?:(?:first|second|third)[- ]degree\s+)?)?"
                             r"(?:murder|manslaughter|homicide|kidnapping|robbery|burglary|arson|assault|rape|sexual assault|"
                             r"child abuse|fraud|theft|stalking|unlawful termination of a pregnancy))\b")
CHARGE_HEDGE_RE = re.compile(r"(?i)\b(?:could|may|might|would|will|faces?|facing|if|potential|possible|seek)\b[^.;]{0,40}$")


DOC_NUM_RE = re.compile(r"(?i)\b(Florida Department of Corrections|FDC|DC|IDOC|CDOC|TDCJ|CDCR|WDOC|DOC|inmate|offender)"
                        r"\s+(?:(?:ID|identification|register)\s+)?(?:number|no\.?|#)\s*:?\s*#?\s*([A-Z]?\d{4,8}[A-Z]?)\b")


def _crime_key(crime: str) -> str:
    return re.sub(r"[^a-z]", "", fold(crime))[:40]


def _strip_lead(name: str) -> str:
    parts = name.split()
    while parts and parts[0] in _LEAD_WORDS and len(parts) > 2:
        parts = parts[1:]
    return " ".join(parts)


def fact_sig(key: str, value: str) -> str:
    """A value's comparison form, so two sources that word one fact differently agree: a case number by its key
    (18CR2003 = 2018CR2003), a prison term by its years and count ('48y:pregnan'), anything else folded."""
    if key == "case_numbers":
        k = case_key(value)
        return "-".join(map(str, k)) if k else fold(value)
    if key == "doc_numbers":
        return re.sub(r"[^0-9a-z]", "", fold(value.split(" ", 1)[-1]))
    if key == "charges":  # "5 counts of first-degree murder" / "solicitation of first-degree murder"
        m = re.match(r"(\d+) counts? of (.+)", value)
        return f"{m.group(1)}:{_crime_key(m.group(2))}" if m else f"?:{_crime_key(value)}"
    if key == "sentence_terms":
        m = re.match(r"(\d+) years", value)
        w = CRIME_WORD_RE.search(value)
        return f"{m.group(1) if m else value}y:{w.group(0).lower() if w else fold(value)}"
    return fold(value)


def facts_in(text: str, names: list[str] | None = None) -> dict:
    """The case facts a page states (nothing is stored): {key: [values]}, custody/custody_state/sentence as
    one-item lists. Used to see which facts independent sources agree on."""
    probe = type("FactProbe", (), {"meta": {}, "subject": {"name": (names or [""])[0], "aliases": (names or [""])[1:]}})()
    out = learn_case_facts(probe, text, names=names)
    return {k: (v if isinstance(v, list) else [v]) for k, v in out.items()}


def learn_case_facts(case, text: str, allow=None, names: list[str] | None = None) -> dict:
    """Case facts stated on an identity-MATCHED page: case number, judge, court, custody facility and state,
    life sentence, prison terms per count and (with names) the subject's date of birth. Stored in
    case.meta['case_facts']; case numbers, judges, courts, facilities, custody and sentence are anchors from then on.
    allow(key, value) -> bool keeps only the facts other sources agree on (crimerecord.learn_agreed_facts).
    Returns what was new."""
    facts = case.meta.setdefault("case_facts", {})
    new = {}

    def ok(key, val):
        return allow is None or allow(key, val)

    def add(key, val):
        val = " ".join(val.split()).strip(" ,.")
        lst = facts.setdefault(key, [])
        if val and ok(key, val) and fact_sig(key, val) not in [fact_sig(key, x) for x in lst]:
            lst.append(val)
            new.setdefault(key, []).append(val)

    def put(key, val):
        if not facts.get(key) and ok(key, val):
            facts[key] = new[key] = val
    for m, key in case_numbers_in(text):
        ctx = text[max(0, m.start() - 60):m.start()].lower()
        after = text[m.end():m.end() + 40]
        form = case_court(key)
        # "case 18CR2003", "No. 18CR2003", "18CR2003 The People v. ...", the court's own form 18CR2003, or a form
        # that cannot be anything but a case number (county-coded, appeal, federal; Supreme Court needs its context)
        if form == "scotus":
            add("case_numbers", m.group(0) + SCOTUS_TAG)
        elif form in ("county-coded", "appeal", "federal") or re.search(r"case|docket|no\.|number|#", ctx) \
                or re.match(r"\s*[:,-]?\s*(?:The\s+)?(?:People|State)\s+(?:of\b|v\.?\s)", after) \
                or re.fullmatch(r"\d{2,4}C[RF]\d{2,7}", m.group(0).replace("-", "").replace(" ", "")):
            add("case_numbers", m.group(0).replace(" ", ""))
    for m in re.finditer(r"\b(?:District |Circuit |Superior |Chief |County )?Judge\s+((?:[A-Z][a-z]+\s+)?(?:[A-Z]\.\s+)?[A-Z][a-z]{2,})\b", text):
        add("judges", m.group(1))
    for m in re.finditer(r"\b((?:[A-Z][a-z]+\s){1,2}County\s+(?:District|Circuit|Superior|Criminal)\s+Court)\b", text):
        add("courts", m.group(1))
    fac_re = (r"\b((?:[A-Z][\w.'-]+\s){1,4}(?:Correctional Institution|Correctional Facility|Correctional Center|"
              r"State Prison|State Penitentiary))(?:\s*(?:in|,)\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?),\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?))?")
    for m in re.finditer(fac_re, text):
        fac = re.sub(r"^(?:The|the|A|At|In|To)\s+", "", m.group(1))
        add("facilities", fac)
        if fac not in (facts.get("facilities") or []):
            continue  # not allowed (no agreement): nothing follows from it
        if not re.search(r"(?i)federal|\bFCI\b|\bUSP\b", fac):
            put("custody", "state")
        st = state_of(m.group(3) or "") if m.group(3) else None
        if st:
            put("custody_state", st)
    if not facts.get("custody_state") and facts.get("facilities"):
        # "Dodge Correctional Institution ... Waupun, Wisconsin" further on, or in the next sentence
        for fac in facts["facilities"]:
            for m in re.finditer(re.escape(fac), text):
                win = text[m.end():m.end() + 160]
                sm = re.search(r"\b(?:in|,)\s+(?:[A-Z][a-z]+(?:\s[A-Z][a-z]+)?,\s+)?([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\b", win)
                st = state_of(sm.group(1)) if sm else None
                if st:
                    put("custody_state", st)
                    break
            if facts.get("custody_state"):
                break
    if not facts.get("custody_state"):
        m = re.search(r"(?i)\b(?:moved|transferred|sent|relocated)\s+to\s+(?:a\s+)?(?:prison|correctional facility|"
                      r"state prison)\s+in\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)", text)
        st = state_of(m.group(1)) if m else None
        if st:
            put("custody_state", st)
            if facts.get("custody_state") == st:
                facts.setdefault("custody", "state")
    m = re.search(r"(?i)\b(\w+)\s+(?:consecutive\s+)?life (?:sentences|terms)\b[^.]{0,60}?without (?:the possibility of )?parole|"
                  r"\blife (?:in prison )?without (?:the possibility of )?parole\b", text)
    if m:
        num = m.group(1) if m.group(1) and m.group(1).lower() in ("two", "three", "four", "five", "six") else ""
        put("sentence", f"{num.lower()} life sentences without parole" if num else "life without parole")
    for m in TERM_RE.finditer(text):
        n = m.group(1).lower()
        n = str(_NUMWORD.get(n, n))
        each = re.search(r"(?i)\beach\b", m.group(0))
        add("sentence_terms", f"{n} years{' each' if each else ''} for {' '.join(m.group(2).split()).lower()}")
    # U3: a corrections department's number for the subject ("DC number 123456", "IDOC #123456"): the key to the
    # department's person page. Recorded, never an identity anchor; the person page must match two anchors itself.
    for m in DOC_NUM_RE.finditer(text):
        add("doc_numbers", f"{m.group(1).upper().replace('FLORIDA DEPARTMENT OF CORRECTIONS', 'FDC')} {m.group(2)}")
    # U2: prosecutor, prosecuting office, investigating agencies, charges with counts
    subject_words = {w for n in (names or []) for w in n.split()}
    for m in PROSECUTOR_RE.finditer(text):
        who = m.group(1) or m.group(2)
        last = who.split()[-1]
        if last in _NOT_PERSON or who.split()[0] in _NOT_PERSON or set(who.split()) & subject_words:
            continue
        add("prosecutors", who)
    for m in PROS_OFFICE_RE.finditer(text):
        add("prosecutor_offices", _strip_lead(m.group(1)))
    from extract import sentences as _sents
    for sent in _sents(text):
        if not INVESTIGATE_RE.search(sent):
            continue
        for m in AGENCY_RE.finditer(sent):
            ag = _strip_lead(m.group(1))
            if ag.split()[0] in _LEAD_WORDS and len(ag.split()) <= 2:
                continue  # "The Police", "Local Police": no agency named
            add("agencies", ag)
    counted = set()
    for m in CHARGE_COUNT_RE.finditer(text):
        if CHARGE_HEDGE_RE.search(text[max(0, m.start() - 60):m.start()]):
            continue
        n = int(m.group(1)) if m.group(1).isdigit() else _CNUM[m.group(1).lower()]
        crime = " ".join(m.group(2).lower().replace(" - ", "-").split())
        crime = re.sub(r"\s+(?:each|total|in all)$", "", crime)
        counted.add(_crime_key(crime))
        add("charges", f"{n} count{'s' if n != 1 else ''} of {crime}")
    for m in CHARGE_PLAIN_RE.finditer(text):
        if CHARGE_HEDGE_RE.search(text[max(0, m.start() - 60):m.start()]):
            continue
        crime = " ".join(m.group(1).lower().split())
        if _crime_key(crime) in counted or any(_crime_key(crime) in fact_sig("charges", x) for x in facts.get("charges", [])):
            continue
        add("charges", crime)
    if names:  # the subject's date of birth, in a sentence that names the subject ("Watts, born May 16, 1985")
        from extract import mentions, parse_date, sentences
        for sent in sentences(text):
            if not mentions(sent, names):
                continue
            dm = re.search(r"(?i)\b(?:born(?:\s+on)?|date of birth(?:\s+(?:is|was|of))?:?|DOB:?)\s+(" + _MON +
                           r"\.?\s+\d{1,2},?\s+(?:19|20)\d{2}|\d{1,2}\s+" + _MON + r"\s+(?:19|20)\d{2}|\d{1,2}/\d{1,2}/(?:19|20)\d{2})", sent)
            if not dm:
                continue
            # the birth must be the subject's: no other person's first name between the subject's name and "born"
            head = sent[:dm.start()]
            last = names[0].split()[-1]
            hits = list(re.finditer(r"(?i)\b" + re.escape(last) + r"\b", head))
            gap = head[hits[-1].end():] if hits else None
            if gap is None or len(gap) > 40 or re.search(r"\b[A-Z][a-z]+", gap):
                continue
            raw = dm.group(1)
            nd = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw)
            d = date(int(nd.group(3)), int(nd.group(1)), int(nd.group(2))) if nd else (parse_date(raw) or None)
            d = d.date() if hasattr(d, "date") and callable(d.date) else d
            if d:
                add("dob", d.isoformat())
                break
    return new


# ---------------------------------------------------------------- dates of sources
def source_date(text: str, url: str = "") -> date | None:
    """When a page was published: a date in its URL, else a DATELINE ("Published Nov. 19, 2018", or a date that
    opens the article). Dates inside the story (an arrest date, a date of birth) are not publication dates, and an
    encyclopedia article has none."""
    m = re.search(r"/(19\d{2}|20\d{2})[/-](\d{1,2})[/-](\d{1,2})(?:/|-|$)", url or "")
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    if re.search(r"wikipedia\.org|wikidata\.org|britannica\.com", url or ""):
        return None
    from extract import parse_date
    head = text.split("=== MAIN ARTICLE TEXT ===", 1)[-1][:600]
    dpat = r"(" + _MON + r"\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2})"
    m = re.search(r"(?i)\b(?:published|updated|posted|last modified|date)\s*(?:on|:)?\s*" + dpat, head) \
        or re.match(r"(?i)\W{0,5}(?:[A-Z][\w ]{0,30}[,:]\s*)?" + dpat + r"\b(?!\s*\))", head.lstrip())
    if m:
        d = parse_date(m.group(1))
        if d:
            return d.date()
    return None


# ---------------------------------------------------------------- verdict
def assess(ids, text: str, when: date | None = None, url: str = "", record: dict | None = None) -> tuple[str, list[str]]:
    """('matched' | 'namesake?' | 'mismatch', reasons). 'mismatch' = rejected: namesake, not the subject.

    record: structured fields of a register entry (e.g. the BOP locator): custody ('federal'/'state'),
    released (a release date, '' or 'LIFE'), facility."""
    spans, mids_seen, mids_wanted = name_spans(text, ids["names"])
    if not spans:
        short = short_name_verdict(ids, text) if not record else None
        return short or ("mismatch", ["full name not found"])
    reasons, anchors, weak = ["full name"], [], []
    if mids_wanted and mids_seen and not (mids_seen & mids_wanted):
        return "mismatch", reasons + [f"different middle initial ({', '.join(sorted(mids_seen)).upper()})"]
    agree, contra = dob_evidence(ids, text)
    if contra:
        return "mismatch", reasons + [contra]
    if agree == "date of birth":
        anchors.append("date of birth")
    elif agree:
        weak.append(agree)
    when = when or source_date(text, url)
    ages = ages_near_name(text, spans, ids["names"])
    if ages:
        fits = [age_fits(ids, a, when) for a in ages]
        if all(x is False for x in fits):
            return "mismatch", reasons + [f"age {ages[0]} does not fit the date of birth"]
        exact = [a for a in ages if when and ids["born"] and age_on(ids["born"], when) == a]
        if exact:
            anchors.append(f"age {exact[0]} fits on {when.isoformat()}")
        elif any(x is True for x in fits):
            a = ages[fits.index(True)]
            weak.append(f"approximate age ({a}" + (f" on {when.isoformat()}" if when else "") + ")")
    other = placed_elsewhere(ids, text, spans)
    if other:
        return "mismatch", reasons + [f"placed in a different state ({other})"]
    t = fold(text)
    if ids.get("life") and any(RELEASED_RE.search(t[max(0, a - 120):b + 160]) for a, b in spans):
        return "mismatch", reasons + ["reported released, but the subject is serving life without parole"]
    if ids.get("life") and any(AT_LARGE_RE.search(t[max(0, a - 120):b + 160]) for a, b in spans):
        return "mismatch", reasons + ["reported at large, but the subject is serving life in prison"]
    if record:
        if record.get("custody") == "federal" and ids.get("custody") == "state":
            return "mismatch", reasons + ["federal custody (Bureau of Prisons), but the subject is held in state prison"]
        rel = (record.get("released") or "").strip()
        if rel and not re.search(r"(?i)life|unknown|not listed", rel) and ids.get("life"):
            return "mismatch", reasons + [f"release date {rel}, but the subject is serving life without parole"]
    j = jurisdiction_in(ids, text)
    if j:
        anchors.append("location")
    elif ids["state"] and location_evidence(ids, text)[0]:
        weak.append("same state")
    if case_number_in(ids, text):
        anchors.append("case number")
    if judge_in(ids, text):
        anchors.append("judge")
    fac = facility_in(ids, text) or (facility_in(ids, record.get("facility", "")) if record else None)
    if fac:
        anchors.append("facility")
    if sentence_in(ids, text):
        anchors.append("known sentence")
    if ids.get("employer") and _has(t, ids["employer"]):
        anchors.append("employer")
    if not anchors:  # nothing ties the page to the subject, and it puts the name somewhere else
        abroad = placed_abroad(ids, text, spans)
        if abroad:
            return "mismatch", reasons + weak + [f"placed in another country ({abroad})"]
        st = other_state_near(ids, text, spans)
        if st:
            return "mismatch", reasons + weak + [f"placed in a different state ({st})"]
        local = paper_abroad(ids, text, url)
        if local:
            return "mismatch", reasons + weak + [f"local paper in {local}; nothing links the page to the subject"]
    reasons += anchors + weak
    if len(anchors) >= 2:
        return "matched", reasons
    if anchors:
        return "namesake?", reasons + [f"only one anchor ({anchors[0]}); two are needed"]
    return "namesake?", reasons + (["name only"] if not weak else ["no strong anchor"])


def page_verdict(ids, text: str, url: str = "") -> tuple[str, list[str]]:
    """assess() for a whole fetched page: a page that never names the subject in full is 'unconfirmed'
    (it may be about the case without naming them), not a contradiction."""
    st, why = assess(ids, text, url=url)
    if st == "mismatch" and why[-1] == "full name not found":
        st = "unconfirmed"
    return st, why


def note(status: str, reasons: list[str]) -> str:
    """The identity tag stored in lead notes. A rejection also carries its reason on its own: rejected=<reason>."""
    tag = f"identity={status} ({', '.join(reasons)})"
    if status == "mismatch" and reasons:
        tag += f"; rejected={reasons[-1].replace(';', ',')}"
    return tag


def parse_note(notes: str) -> str | None:
    m = re.search(r"\bidentity[= ](matched|namesake\?|mismatch|unconfirmed)", notes or "")
    return m.group(1) if m else None


def reason_of(notes: str) -> str:
    """The reasons in a lead's identity tag ('' if none); reasons may hold one level of brackets."""
    m = re.search(r"\bidentity[= ](?:matched|namesake\?|mismatch|unconfirmed)\s*\(((?:[^()]|\([^()]*\))*)\)", notes or "")
    return m.group(1) if m else ""


def rejection_reason(notes: str) -> str:
    """Why a source was rejected as a namesake."""
    m = re.search(r"\brejected=([^;|]+)", notes or "")
    if m:
        return m.group(1).strip()
    r = reason_of(notes)
    return r.split(", ")[-1] if r else ""
