"""Identity verification: is this source about THIS person, or a namesake?

A source counts as MATCHED only when it names the subject in full AND agrees
on at least one more identifier:
  * date of birth (any common format) or birth year ("born 1985"),
  * age, checked against the date of birth AT THE SOURCE'S DATE (±1 year);
    an undated age can only rule a source out, never in,
  * location (city / county / state; never the country alone),
  * a known case number.
Name-only sources are "namesake?". A source that contradicts an identifier
(a different date of birth, an impossible age, a different middle initial)
is "mismatch". Age alone never matches when the source places the person in
a different US state.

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
    if not born and re.fullmatch(r"\s*\d{4}\s*", s.get("dob", "") or ""):
        born = None  # year only: kept as birth_year
    age_range = None
    m = re.match(r"\s*(\d{1,3})\s*[-–]\s*(\d{1,3})\s*$", s.get("age_range", "") or "")
    if m:
        age_range = (int(m.group(1)), int(m.group(2)))
    year = born.year if born else (int(s["dob"].strip()) if re.fullmatch(r"\s*\d{4}\s*", s.get("dob", "") or "") else None)
    cases = [x for x in (s.get("case_numbers") or []) if x]
    return {"names": [s["name"]] + list(s.get("aliases", [])), "loc": tokens, "state": st, "born": born,
            "birth_year": year, "age_range": age_range, "dob_text": s.get("dob", ""), "case_numbers": cases}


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
        rx = re.compile(r"\b" + re.escape(first) + r"((?:\s+(?!(?:and|or|of|the|was|is|to|de|van|von)\b)"
                        r"[a-z][a-z'-]*\.?){0,2})\s+" + re.escape(last) + r"\b")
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
    return sorted(set(spans)), seen, wanted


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


def age_fits(ids, age: int, when: date | None) -> bool | None:
    """True/False when it can be decided; None when it cannot (undated and plausible)."""
    today = date.today()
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
    today = date.today()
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


def case_number_in(ids, text: str) -> bool:
    if not ids["case_numbers"]:
        return False
    t = _norm_case(text)
    return any(len(_norm_case(c)) >= 5 and _norm_case(c) in t for c in ids["case_numbers"])


# ---------------------------------------------------------------- dates of sources
def source_date(text: str, url: str = "") -> date | None:
    """Best guess at when a page was published: a date in its URL, else a dateline near the top."""
    m = re.search(r"/(19\d{2}|20\d{2})[/-](\d{1,2})[/-](\d{1,2})(?:/|-|$)", url or "")
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    from extract import parse_date
    head = text.split("=== MAIN ARTICLE TEXT ===", 1)[-1][:600]
    for m in re.finditer(r"(?i)\b" + _MON + r"\s+\d{1,2},?\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b", head):
        d = parse_date(m.group(0))
        if d:
            return d.date()
    return None


# ---------------------------------------------------------------- verdict
def assess(ids, text: str, when: date | None = None, url: str = "") -> tuple[str, list[str]]:
    """('matched' | 'namesake?' | 'mismatch', reasons)."""
    spans, mids_seen, mids_wanted = name_spans(text, ids["names"])
    if not spans:
        return "mismatch", ["full name not found"]
    reasons = ["full name"]
    if mids_wanted and mids_seen and not (mids_seen & mids_wanted):
        return "mismatch", reasons + [f"different middle initial ({', '.join(sorted(mids_seen)).upper()})"]
    agree, contra = dob_evidence(ids, text)
    if contra:
        return "mismatch", reasons + [contra]
    if agree:
        reasons.append(agree)
    when = when or source_date(text, url)
    ages = ages_near_name(text, spans, ids["names"])
    if ages:
        fits = [age_fits(ids, a, when) for a in ages]
        if any(x is True for x in fits):
            reasons.append(f"age {ages[fits.index(True)]} fits" + (f" on {when.isoformat()}" if when else ""))
        elif all(x is False for x in fits):
            return "mismatch", reasons + [f"age {ages[0]} does not fit the date of birth"]
    loc_ok, loc_bad = location_evidence(ids, text)
    if loc_ok:
        reasons.append("location")
    if case_number_in(ids, text):
        reasons.append("case number")
    extra = reasons[1:]
    if not extra:
        return "namesake?", reasons + ["name only"]
    if all(r.startswith("age") for r in extra) and loc_bad:
        return "namesake?", reasons + ["but placed in a different state"]
    return "matched", reasons


def page_verdict(ids, text: str, url: str = "") -> tuple[str, list[str]]:
    """assess() for a whole fetched page: a page that never names the subject in full is 'unconfirmed'
    (it may be about the case without naming them), not a contradiction."""
    st, why = assess(ids, text, url=url)
    if st == "mismatch" and why[-1] == "full name not found":
        st = "unconfirmed"
    return st, why


def note(status: str, reasons: list[str]) -> str:
    """The identity tag stored in lead notes."""
    return f"identity={status} ({', '.join(reasons)})"


def parse_note(notes: str) -> str | None:
    m = re.search(r"\bidentity[= ](matched|namesake\?|mismatch|unconfirmed)", notes or "")
    return m.group(1) if m else None
