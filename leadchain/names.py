"""R2 (LeadChain v2): one name model for a person, used everywhere a page is checked for the subject.

The old matcher took the LAST input word as the surname and anything between as a middle name. It knew nothing
of maiden or married names, "Last, First" input, titles ("Dr"), particles ("van", "al"), apostrophes
("D'Ippolito" / "Dippolito"), nicknames, or court captions. A caption with only the surname ("Dippolito v. State")
was "full name not found", so the subject's own appellate opinions were rejected.

A person is modelled as:
  given    the first given name and its nickname variants        (christopher, chris)
  middles  known middle names                                    (lee)
  families every family name: birth, maiden, married, hyphen parts (dippolito; smith-jones, smith, jones)

A FULL mention is: a given variant, at most two middle words, a family name ("Christopher Lee Watts",
"Chris Watts", "Dalia Dippolito"); or "Family, Given" (registers, DOC records); or one joined word ("#ChrisWatts").
A middle word that is itself one of the person's own names is never a different middle name.
A CAPTION mention is the family name in a case caption: "State v. Dippolito", "Dippolito v. State",
"People v. Kohberger". It says who the case is against, and a caption naming the subject as appellant or
petitioner against the State means a conviction was being appealed.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

TITLES = {"dr", "doctor", "mr", "mrs", "ms", "miss", "mx", "prof", "professor", "sir", "dame", "rev", "hon",
          "judge", "sheikh", "shaikh", "sh", "eng", "engr", "capt", "sgt", "officer", "det"}
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v", "md", "phd", "esq", "dds", "do", "mbbs", "frcs"}
PARTICLES = {"de", "da", "del", "della", "di", "du", "van", "von", "der", "den", "le", "la", "al", "el", "bin",
             "ibn", "abu", "st", "ten", "ter", "dos", "das", "mac", "bint"}
# common English nickname pairs (both directions); a model can always add more through aliases
NICK = {
    "christopher": ["chris", "topher", "kit"], "bryan": ["bry"], "brian": ["bri"], "robert": ["rob", "bob", "bobby"],
    "william": ["will", "bill", "billy", "liam"], "richard": ["rick", "rich", "dick"], "michael": ["mike", "mick"],
    "james": ["jim", "jimmy", "jamie"], "joseph": ["joe", "joey"], "thomas": ["tom", "tommy"], "daniel": ["dan", "danny"],
    "anthony": ["tony"], "matthew": ["matt"], "nicholas": ["nick"], "jonathan": ["jon"], "john": ["jack", "johnny"],
    "elizabeth": ["liz", "beth", "betty", "eliza"], "katherine": ["kate", "kathy", "katie"], "jennifer": ["jen", "jenny"],
    "margaret": ["maggie", "peggy", "meg"], "patricia": ["pat", "patty", "trish"], "rebecca": ["becky"],
    "samuel": ["sam"], "samantha": ["sam"], "alexander": ["alex"], "alexandra": ["alex"], "benjamin": ["ben"],
    "edward": ["ed", "eddie", "ted"], "steven": ["steve"], "stephen": ["steve"], "timothy": ["tim"],
    "gregory": ["greg"], "jeffrey": ["jeff"], "kenneth": ["ken"], "ronald": ["ron"], "donald": ["don"],
    "scott": ["scotty"], "lawrence": ["larry"], "theodore": ["ted", "teddy"], "zachary": ["zach"],
    "mohammed": ["mohamed", "muhammad", "mohammad"], "mahaveer": ["mahavir"],
}
_REV: dict[str, set[str]] = {}
for _full, _short in NICK.items():
    for _s in _short:
        _REV.setdefault(_s, set()).add(_full)

STOP_MIDDLE = {"and", "or", "of", "the", "was", "is", "to", "a", "an", "in", "on", "at", "by", "for", "who", "has",
               "had", "said", "says", "v", "vs"}
SOVEREIGN = r"(?:the\s+)?(?:state(?:\s+of\s+[a-z]+(?:\s+[a-z]+)?)?|people(?:\s+of\s+the\s+state\s+of\s+[a-z]+(?:\s+[a-z]+)?)?|" \
            r"commonwealth(?:\s+of\s+[a-z]+)?|united\s+states(?:\s+of\s+america)?|u\.\s?s\.|government|crown|r|regina|rex)"


def fold(s: str) -> str:
    """Lower case, accents removed. Kept the same length as the input where possible, so spans map back."""
    out = []
    for c in s or "":
        d = unicodedata.normalize("NFKD", c)
        base = "".join(x for x in d if not unicodedata.combining(x))
        ch = (base[:1] if base else c).lower()
        out.append("'" if ch in "’‘`" else ch)
    return "".join(out)


def _tok(s: str) -> list[str]:
    s = fold(s).replace("’", "'")
    s = re.sub(r"\([^)]*\)", lambda m: " " + m.group(0).strip("()") + " ", s)
    return [t.strip(".,;:") for t in re.split(r"\s+", s) if t.strip(".,;:")]


def _family_rx(fam: str) -> str:
    """A family name as a regex: apostrophes optional either way (o'brien / obrien, d'ippolito / dippolito),
    hyphen or space between parts of a compound."""
    plain = fam.replace("'", "")
    parts = re.split(r"[-\s]+", plain)
    out = []
    for p in parts:
        if len(p) < 3:
            out.append(re.escape(p))
            continue
        # an optional apostrophe after the first or second letter
        out.append(re.escape(p[0]) + "'?" + re.escape(p[1]) + "'?" + re.escape(p[2:]))
    return r"[-\s]?".join(out)


@dataclass
class NameModel:
    display: str
    given: set[str] = field(default_factory=set)
    middles: set[str] = field(default_factory=set)
    families: set[str] = field(default_factory=set)
    initials: set[str] = field(default_factory=set)
    one_word: bool = False

    # ------------------------------------------------------------ parsing
    @staticmethod
    def parse(name: str) -> tuple[list[str], list[str], list[str]]:
        """(given names, middle names, family names) of one written name."""
        raw = fold(name).replace("’", "'")
        extra_fam = []
        m = re.search(r"\b(?:nee|née|born|formerly|maiden name)\s+([a-z'\-]+)", raw)
        if m:  # "Jane Smith (née Doe)": Doe is a family name too
            extra_fam.append(m.group(1))
            raw = raw[:m.start()] + raw[m.end():]
        if "," in raw and not re.search(r",\s*(?:jr|sr|ii|iii|iv|md|phd|esq)\b", raw):
            last, _, rest = raw.partition(",")  # "Dippolito, Dalia" (registers, DOC records)
            raw = rest + " " + last
        toks = [t for t in _tok(raw) if t not in TITLES and t not in SUFFIXES and t not in ("a/k/a", "aka")]
        if not toks:
            return [], [], extra_fam
        if len(toks) == 1:
            return [], [], [toks[0]] + extra_fam
        # family name: the last word, joined with any particles right before it ("van der berg", "al nahyan")
        i = len(toks) - 1
        while i - 1 >= 1 and toks[i - 1] in PARTICLES:
            i -= 1
        family = " ".join(toks[i:])
        given, middles = toks[0], toks[1:i]
        fams = [family] + extra_fam
        if "-" in family:  # "smith-jones": either half alone is also used
            fams += [p for p in family.split("-") if len(p) > 1]
        return [given], middles, fams

    @classmethod
    def build(cls, primary: str, aliases=(), maiden=(), married=()) -> "NameModel":
        m = cls(display=primary)
        for n in [primary, *aliases]:
            g, mids, fams = cls.parse(n)
            if not g and fams and n is not primary:
                m.families.update(fams)  # a bare surname alias
                continue
            m.given.update(g)
            m.middles.update(mids)
            m.families.update(fams)
        for f in [*maiden, *married]:
            m.families.update(cls.parse(f)[2] or [fold(f).strip()])
        for g in list(m.given):  # nicknames both ways: chris <-> christopher
            m.given.update(NICK.get(g, []))
            m.given.update(_REV.get(g, set()))
        m.given.discard("")
        m.middles -= m.given | m.families
        m.initials = {x[0] for x in m.middles if x}
        m.one_word = not m.given
        return m

    @classmethod
    def from_case(cls, case) -> "NameModel":
        s = case.subject
        return cls.build(s["name"], s.get("aliases", []) or [], s.get("maiden_names", []) or [],
                         s.get("married_names", []) or [])

    # ------------------------------------------------------------ matching
    def own_words(self) -> set[str]:
        out = set(self.given) | set(self.middles)
        for f in self.families:
            out.update(re.split(r"[-\s]+", f.replace("'", "")))
        return {w for w in out if w}

    def _g(self) -> str:
        return "(?:" + "|".join(sorted((re.escape(g) for g in self.given), key=len, reverse=True)) + ")"

    def _f(self) -> str:
        return "(?:" + "|".join(sorted((_family_rx(f) for f in self.families), key=len, reverse=True)) + ")"

    def full_spans(self, text: str) -> list[tuple[int, int, str]]:
        """Full mentions: (start, end, middle words seen) in the folded text."""
        if not self.families or not self.given:
            return []
        t = fold(text)
        g, f = self._g(), self._f()
        stop = "|".join(sorted(STOP_MIDDLE))
        out = []
        mid = r"((?:\s+(?!(?:" + stop + r")\b)(?:[a-z]\.?|[a-z][a-z'\-]+)(?![\w.])){0,2})"
        for m in re.finditer(r"(?<![a-z])" + g + mid + r"\s+" + f + r"(?![a-z])", t):
            out.append((m.start(), m.end(), m.group(1).strip()))
        for m in re.finditer(r"(?<![a-z])" + f + r",\s+" + g + r"(?![a-z])", t):  # "Watts, Christopher"
            out.append((m.start(), m.end(), ""))
        # "Christopher and [someone] Watts": a couple sharing the family name still names the subject in full
        for m in re.finditer(r"(?<![a-z])" + g + r"\s+(?:and|&)\s+[a-z'\-]+\s+" + f + r"(?![a-z])", t):
            out.append((m.start(), m.end(), ""))
        for m in re.finditer(r"(?<![a-z])" + g + r"[-_.]?" + f + r"(?![a-z])", t):  # "#ChrisWatts", "chris_watts"
            out.append((m.start(), m.end(), ""))
        seen, res = set(), []
        for s in sorted(out):
            if (s[0], s[1]) not in seen:
                seen.add((s[0], s[1]))
                res.append(s)
        return res

    def surname_spans(self, text: str) -> list[tuple[int, int]]:
        if not self.families:
            return []
        t = fold(text)
        return sorted({m.span() for m in re.finditer(r"(?<![a-z])" + self._f() + r"(?![a-z])", t)})

    def middle_conflicts(self, text: str) -> set[str]:
        """Middle initials seen in full mentions that cannot be this person: not one of their own name words and
        not the initial of a known middle name. Empty when the person's middle name is unknown."""
        if not self.middles:
            return set()
        own = self.own_words()
        bad = set()
        good = False
        for _, _, mid in self.full_spans(text):
            words = [w.strip(".") for w in mid.split()]
            words = [w for w in words if w and w not in own]
            if not mid.strip():
                continue
            if not words:
                good = True
                continue
            w = words[0]
            if (len(w) == 1 and w in self.initials) or w in self.middles:
                good = True
            else:
                bad.add(w[0])
        return set() if good else bad

    def captions(self, text: str) -> list[dict]:
        """Case captions naming the subject's family name: [{'side': 'defendant'|'appellant', 'text': ...}]."""
        if not self.families:
            return []
        t = fold(text)
        f = r"(?:" + self._g() + r"\s+(?:[a-z][a-z'\-]*\.?\s+){0,2})?" + self._f()  # given, <= 2 middles/initials
        out = []
        for m in re.finditer(r"(?<![a-z])" + SOVEREIGN + r",?\s+(?:appellant|appellee|petitioner|respondent|"
                             r"plaintiff)?[,\s]*v(?:s)?\.?\s+" + f + r"(?![a-z])", t):
            out.append({"side": "defendant", "text": m.group(0).strip()})
        for m in re.finditer(r"(?<![a-z])" + f + r",?\s+(?:\(?(?:appellant|petitioner|defendant)\)?[,\s]*)?v(?:s)?\.?\s+"
                             + SOVEREIGN + r"(?![a-z])", t):
            out.append({"side": "appellant", "text": m.group(0).strip()})
        # "DALIA DIPPOLITO, Appellant, v. STATE OF FLORIDA, Appellee" is already caught by the second pattern
        return out

    def mentions(self, text: str) -> dict:
        """What the text says about the name: counts of full and surname-only mentions, captions, conflicts."""
        full = self.full_spans(text)
        sur = self.surname_spans(text)
        return {"full": len(full), "surname_only": max(0, len(sur) - len(full)), "captions": self.captions(text),
                "middle_conflict": sorted(self.middle_conflicts(text))}

    def names_in_full(self, text: str) -> bool:
        return bool(self.full_spans(text))


def model_for(names: list[str]) -> NameModel:
    """A model from a plain list: the first name is the primary, the rest aliases."""
    names = [n for n in names if n and n.strip()]
    return NameModel.build(names[0], names[1:]) if names else NameModel(display="")
