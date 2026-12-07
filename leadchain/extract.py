"""Mechanical text helpers: sentences, claims, dates, corroboration, social links."""
from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import urlparse

MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|December|"
          "Jan\\.?|Feb\\.?|Mar\\.?|Apr\\.?|Jun\\.?|Jul\\.?|Aug\\.?|Sept?\\.?|Oct\\.?|Nov\\.?|Dec\\.?")
DATE_RE = re.compile(r"\b(?:(?:" + MONTHS + r")\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|\d{1,2}\s+(?:" + MONTHS +
                     r")\s+\d{4}|\d{4}-\d{2}-\d{2})\b")
MONTH_YEAR_RE = re.compile(r"\b(?:" + MONTHS + r")\s+\d{4}\b")
FACT_WORDS = re.compile(
    r"(?i)\b(pleaded|pled|plea|sentenced|sentence|charged|charges|convicted|conviction|arrested|arrest|"
    r"murder|murders|homicide|court|judge|prosecutor|district attorney|life|parole|guilty|police|"
    r"investigators|confess\w*|affidavit|indict\w*|trial|prison|inmate|custody|reported missing|"
    r"bodies|found|autopsy|testif\w*|interview|founded|founder|co-founder|ceo|managing director|"
    r"owner|opened|launched|employees|headquartered|roastery|company|"
    # fr / de / es / it / pt / nl
    r"condamn\w*|inculp\w*|arrêt\w*|tribunal|procès|enquête|meurtre|verurteil\w*|angeklagt|festgenommen|gericht|"
    r"prozess|mord|ermittl\w*|condenad\w*|acusad\w*|detenid\w*|juicio|asesinato|condannat\w*|arrestat\w*|"
    r"processo|omicidio|tribunale|preso|julgamento|assassinato|veroordeeld|gearresteerd|rechtbank|moord|"
    r"fondateur|gründer|fundador|fondatore|oprichter|directeur|geschäftsführer|director)\b")
STOP = set("""the a an and or of to in on at for with by from as is was were be been are that this these those
his her their its it he she they them him said says say after before into over about than then also
which who whom what when where while would could should may might will has have had not but out
""".split())

SOCIAL_HOSTS = {
    "instagram.com": "Instagram", "facebook.com": "Facebook", "x.com": "X", "twitter.com": "X",
    "linkedin.com": "LinkedIn", "tiktok.com": "TikTok", "youtube.com": "YouTube",
    "pinterest.com": "Pinterest", "threads.net": "Threads", "github.com": "GitHub",
    "snapchat.com": "Snapchat", "wa.me": "WhatsApp (business)", "t.me": "Telegram",
}


NAV_HEAD = re.compile(r"(?i)^\W*(?:read more|read next|related(?: stories| articles| coverage| content| news| links)?|"
                      r"recommended(?: for you| stories)?|more (?:from|on|stories|news|coverage)|also read|see also|"
                      r"you (?:may|might) also like|trending(?: now| stories)?|most (?:read|popular|viewed)|"
                      r"latest (?:news|stories|headlines)|top stories|watch(?: more| now)?|editor'?s picks|in other news|"
                      r"previous(?: story| article)?|next(?: story| article)?|sponsored|advertisement)\b\W*")
_END = re.compile(r"[.!?…\"”’')\]]$")


def strip_boilerplate(text: str) -> str:
    """Drop navigation and teaser text before sentence extraction: "Read more: …" / "Related stories" lines and the
    headline lists under them, and stand-alone headline lines (no closing punctuation), which otherwise glue onto
    the next sentence and read as facts."""
    out, listing = [], False
    for ln in text.split("\n"):
        s = ln.strip()
        if not s:
            out.append("")
            continue
        if NAV_HEAD.match(s):
            listing = True
            continue
        headline = not _END.search(s) and len(s) < 200
        if listing and headline:
            continue  # an item of the headline list (a sentence with closing punctuation ends the list)
        listing = False
        if headline and len(s.split()) <= 25:
            out.append("")  # a headline / teaser line: a block break, not a sentence
            continue
        out.append(s)
    return "\n".join(out)


def sentences(text: str) -> list[str]:
    text = strip_boilerplate(text)
    text = re.sub(r"\s*\n\s*\n\s*", " \u2029 ", text)  # paragraph breaks end a sentence
    # an appended update stamp starts a new sentence ("…is convicted of a crime. Update 11/6/2018: … pleads guilty")
    text = re.sub(r"\s+(?=(?:UPDATE|Update|Updated|Editor'?s note)\b\s*[:\-–—]?\s*(?:\(?\d|[A-Z][a-z]+\.? \d))",
                  " \u2029 ", text)
    text = re.sub(r"\s+", " ", text)
    parts = [p for chunk in text.split("\u2029")
             for p in re.split(r"(?<=[.!?])\s+(?=[^\W\d_a-z]|[\"“«(¿¡])|(?<=[。！？])", chunk)]
    return [p.strip() for p in parts if 40 <= len(p.strip()) <= 450]


def mentions(sentence: str, names: list[str]) -> bool:
    from intl import fold
    s = fold(sentence)
    for n in names:
        n = fold(n).strip()
        if not n:
            continue
        if n in s:
            return True
        last = n.split()[-1]
        if len(last) > 3 and re.search(r"\b" + re.escape(last) + r"\b", s):
            return True
    return False


def claims_from_text(text: str, names: list[str], limit: int = 12) -> list[tuple[str, float]]:
    """Pick fact-like sentences about the subject. Returns [(sentence, score)]."""
    out = []
    seen = set()
    for s in sentences(text):
        if not mentions(s, names):
            continue
        if re.search(r"(?i)cookie|subscribe|newsletter|advertis|sign up|privacy policy|all rights reserved|"
                     r"click here|share this|related:|getty images|photo:|image:", s):
            continue
        facts = len(FACT_WORDS.findall(s))
        dates = len(DATE_RE.findall(s)) + len(MONTH_YEAR_RE.findall(s))
        nums = len(re.findall(r"\b\d+\b", s)) + len(re.findall(r"\b(?:19|20)\d{2}\b", s))
        score = facts * 1.0 + dates * 1.5 + min(nums, 3) * 0.3
        if score < 1.5:
            continue
        key = " ".join(key_terms(s)[:8])
        if key in seen:
            continue
        seen.add(key)
        out.append((s, score))
    out.sort(key=lambda x: -x[1])
    return out[:limit]


def key_terms(s: str) -> list[str]:
    toks = re.findall(r"[A-Za-z][A-Za-z'-]+|\d+", s.lower())
    nums = [t for t in toks if t.isdigit()]
    words = [t for t in toks if not t.isdigit() and t not in STOP and len(t) >= 5]
    return nums + sorted(set(words), key=lambda w: (-len(w), w))


def corroborates(claim: str, other_text: str, threshold: float = 0.6) -> bool:
    terms = key_terms(claim)
    nums = [t for t in terms if t.isdigit()]
    words = [t for t in terms if not t.isdigit()][:10]
    if len(words) < 4:
        return False
    o = other_text.lower()
    w_hit = sum(1 for w in words if re.search(r"\b" + re.escape(w) + r"\b", o)) / len(words)
    n_ok = all(re.search(r"\b" + n + r"\b", o) for n in nums[:3])
    return w_hit >= threshold and n_ok


# a day written without a year ("Aug. 15", "on Nov. 6", "15 August"), and US numeric dates ("11/6/2018")
MONTH_DAY_RE = re.compile(r"\b(?:(" + MONTHS + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!,?\s*\d{4})(?!\s*:\d)|"
                          r"(\d{1,2})(?:st|nd|rd|th)?\s+(" + MONTHS + r")\b(?!,?\s*\d{4}))")
NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/((?:19|20)\d{2})\b")
_MON = {m[:3].lower(): i for i, m in enumerate("January February March April May June July August September October "
                                               "November December".split(), 1)}


def _month(word: str) -> int | None:
    return _MON.get(word.strip(".").lower()[:3])


def dated_spans(s: str, ref=None) -> list[tuple[int, datetime]]:
    """Every date in s with its position: full dates, US numeric dates (M/D/YYYY), and days without a year, whose
    year comes from ref (the page's publication date: the most recent such day on or before it) or from the one
    year written in s. A day with no way to tell its year is skipped."""
    out = [(m.start(), parse_date(m.group(0))) for m in DATE_RE.finditer(s)]
    for m in NUMERIC_DATE_RE.finditer(s):
        try:
            out.append((m.start(), datetime(int(m.group(3)), int(m.group(1)), int(m.group(2)))))
        except ValueError:
            pass
    years = set(re.findall(r"\b((?:19|20)\d{2})\b", s))
    for m in MONTH_DAY_RE.finditer(s):
        mon = _month(m.group(1) or m.group(4))
        day = int(m.group(2) or m.group(3))
        if not mon or not 1 <= day <= 31:
            continue
        try:
            if ref is not None:
                d = datetime(ref.year, mon, day)
                if d.date() > (ref if not isinstance(ref, datetime) else ref.date()):
                    d = datetime(ref.year - 1, mon, day)
            elif len(years) == 1:
                d = datetime(int(next(iter(years))), mon, day)
            else:
                continue
        except ValueError:
            continue
        if not any(abs(i - m.start()) < 3 for i, _ in out):
            out.append((m.start(), d))
    return sorted((i, d) for i, d in out if d)


def find_dates(s: str) -> list[str]:
    return DATE_RE.findall(s)


def parse_date(s: str) -> datetime | None:
    s = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", s.replace(".", "")).replace(",,", ",")
    s = re.sub(r"\bSept\b", "Sep", s)
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(" ".join(s.replace(",", ", ").split()).replace(" ,", ","), fmt)
        except ValueError:
            continue
    return None


def social_links(links: list[tuple[str, str]]) -> dict[str, str]:
    out = {}
    for href, _ in links:
        try:
            host = (urlparse(href).hostname or "").lower().removeprefix("www.")
        except ValueError:
            continue
        for h, label in SOCIAL_HOSTS.items():
            if host == h or host.endswith("." + h):
                path = urlparse(href).path.strip("/")
                if path and not re.search(r"(?i)share|sharer|intent|dialog|plugins|login", href):
                    out.setdefault(label, href.split("?")[0])
    return out
