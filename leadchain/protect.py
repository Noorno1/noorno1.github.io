"""Protected people: minors, victims' relatives and private witnesses (plain code, no LLM).

* detect(): names introduced in a page as a child ("Bella, 4,", "his daughters Bella and Celeste", "4-year-old
  Celeste"), a relative ("her father, Frank Smith", "Shanann's brother Frankie") or a private witness
  ("neighbour Nate Jones", "a friend, Anna Lee"). Spouses are not auto-protected (a spouse victim is usually the
  centre of the public record); public officials (police, prosecutors, judges) never are.
* The redact list keeps only SHA-256 hashes of the folded name variants (full name, first name, and a surname
  that is not the subject's), with the label to show: "[child]", "[relative]", "[witness]". No protected name is
  written to case.json.
* redact(): replaces those names in any text (lead summaries, quotes, notes, report, record sheet, PDF, graph,
  Obsidian note, the LLM summary). Only capitalised words are candidates, so "a frank answer" stays.
* scan(): the final check over every output file: any protected name (hashed list or the plain add-person list)
  that is still present is a failure, and the build stops.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

LABEL = {"minor": "[child]", "relative": "[relative]", "witness": "[witness]"}
NAME = r"[A-Z][a-z][A-Za-z'’-]+"
_STOP = set("""The A An He She They His Her Their It Its In On At Of For From With By And Or But Mr Mrs Ms Miss Dr
Police Sheriff Court County District State Judge Detective Agent Officer Prosecutor Prosecutors Attorney Coroner
Investigators Authorities January February March April May June July August September October November December
Monday Tuesday Wednesday Thursday Friday Saturday Sunday Colorado Wisconsin North South East West New Weld
Frederick Denver CBS CNN NBC ABC Fox News People Facebook Instagram Twitter Netflix Christmas God""".split())
REL = (r"father|mother|dad|mom|mum|brother|sister|parents|uncle|aunt|cousin|grandmother|grandfather|grandparents|"
       r"stepfather|stepmother|stepson|stepdaughter|niece|nephew|father-in-law|mother-in-law|brother-in-law|"
       r"sister-in-law|in-laws|son|sons|daughter|daughters|child|children|kids|twin|twins|baby|toddler|infant")
CHILD_REL = r"son|sons|daughter|daughters|child|children|kids|twin|twins|baby|toddler|infant|stepson|stepdaughter"
WIT = r"neighbou?rs?|witness(?:es)?|friends?|co-?workers?|colleagues?|babysitter|roommates?|classmates?|nanny"
OWNER = r"(?:her|his|their|the (?:victims?|couple|family)'?s?|" + NAME + r"(?:'s|’s))"


def fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower().strip()


def _h(s: str) -> str:
    return hashlib.sha256(("leadchain:" + " ".join(fold(s).split())).encode()).hexdigest()


def _names_in(chunk: str) -> list[str]:
    """'Bella and Celeste' / 'Frank Rzucek' / 'Bella, 4, and Celeste, 3' -> names (1-2 capitalised words)."""
    out = []
    for m in re.finditer(r"(" + NAME + r")(?:\s+(" + NAME + r"))?", chunk):
        a, b = m.group(1), m.group(2)
        if a in _STOP:
            continue
        out.append(f"{a} {b}" if b and b not in _STOP else a)
    return out


def detect(text: str, subject_names: list[str]) -> list[tuple[str, str]]:
    """[(name, role)] for minors, relatives and private witnesses named in text. role: minor|relative|witness."""
    if not text:
        return []
    subj = {fold(n) for n in subject_names} | {fold(n).split()[0] for n in subject_names if n.split()}
    found: dict[str, str] = {}

    def add(name: str, role: str):
        name = " ".join(name.split())
        if not name or fold(name) in subj or name in _STOP:
            return
        if role == "minor" or found.get(name) != "minor":
            found[name] = role
    t = " ".join(text.split())
    # "Bella, 4," / "Celeste (3)" / "4-year-old Bella": a minor by age
    for m in re.finditer(r"\b(" + NAME + r"(?:\s" + NAME + r")?)\s*(?:,\s*|\()(\d{1,2})\s*[,)]", t):
        if int(m.group(2)) < 18:
            add(m.group(1), "minor")
    for m in re.finditer(r"\b(\d{1,2})[- ]year[- ]old\s+(?:daughter\s+|son\s+|girl\s+|boy\s+)?(" + NAME + r"(?:\s" + NAME + r")?)", t):
        if int(m.group(1)) < 18:
            add(m.group(2), "minor")
    # "his daughters, Bella and Celeste" / "her father, Frank Rzucek" / "Shanann's brother Frankie"
    for m in re.finditer(r"\b" + OWNER + r"\s+(?:\w+\s+)?((?i:" + REL + r"))\s*,?\s+((?:" + NAME + r"(?:\s*,\s*\d{1,2}\s*,)?"
                         r"(?:\s+" + NAME + r")?(?:\s*,\s*|\s+and\s+|\s+&\s+)?){1,4})", t):
        role = "minor" if re.fullmatch(CHILD_REL, m.group(1).lower()) else "relative"
        for n in _names_in(m.group(2)):
            add(n, role)
    # "Frank Rzucek, her father," (appositive after the name)
    for m in re.finditer(r"\b(" + NAME + r"\s" + NAME + r"),\s+" + OWNER + r"\s+(?:\w+\s+)?(" + REL + r")\b", t):
        add(m.group(1), "minor" if re.fullmatch(CHILD_REL, m.group(2).lower()) else "relative")
    # "neighbour Nate Trinastich" / "a friend, Nickole Atkinson" / "Nate Smith, a neighbour,"
    for m in re.finditer(r"\b(?i:a |an |the |their |his |her )?(?i:" + WIT + r")\s*,?\s+(" + NAME + r"\s" + NAME + r")", t):
        add(m.group(1), "witness")
    for m in re.finditer(r"\b(" + NAME + r"\s" + NAME + r"),\s+(?:a|an|the|their|his|her)\s+(?:\w+\s+)?(?i:" + WIT + r")\b", t):
        add(m.group(1), "witness")
    return sorted(found.items())


def variants(name: str, subject_names: list[str]) -> list[str]:
    """Full name, first name, and the surname when it is not the subject's (children share the subject's surname)."""
    parts = name.split()
    out = [name]
    subj_tokens = {fold(p) for n in subject_names for p in n.split()}
    if len(parts) >= 2:
        if fold(parts[0]) not in subj_tokens:
            out.append(parts[0])
        if fold(parts[-1]) not in subj_tokens:
            out.append(parts[-1])
    return out


def remember(case, found: list[tuple[str, str]]) -> int:
    """Add detected people to the case's hashed redact list. Returns how many variants were new."""
    if not found:
        return 0
    subj = [case.subject["name"]] + list(case.subject.get("aliases", []))
    hashes = case.meta.setdefault("redact_hashes", {})
    new = 0
    for name, role in found:
        for v in variants(name, subj):
            k = _h(v)
            if k not in hashes or (role == "minor" and hashes[k] != LABEL["minor"]):
                new += k not in hashes
                hashes[k] = LABEL[role]
    return new


_CAND = re.compile(r"[A-Z][\w'’-]*(?:\s+[A-Z][\w'’-]*){0,2}")


def redact(text: str, hashes: dict, plain: list[dict] | None = None) -> tuple[str, int]:
    """Replace hashed (and plain add-person) protected names. Returns (text, replacements)."""
    if not text or not (hashes or plain):
        return text, 0
    n = 0

    def sub_run(m):
        nonlocal n
        words = m.group(0).split()
        out, i = [], 0
        while i < len(words):
            for k in (3, 2, 1):
                if i + k > len(words):
                    continue
                span = words[i:i + k]
                suffix = ""
                last = span[-1]
                mm = re.match(r"(.+?)('s|’s|')$", last)
                if mm:
                    span = span[:-1] + [mm.group(1)]
                    suffix = mm.group(2)
                label = hashes.get(_h(" ".join(span)))
                if label:
                    out.append(label + suffix)
                    n += 1
                    i += k
                    break
            else:
                out.append(words[i])
                i += 1
        return " ".join(out)
    text = _CAND.sub(sub_run, text)
    for p in plain or []:
        label = p.get("redact_as") or LABEL.get(p.get("role"), "[protected]")
        for v in [p["name"]] + ([p["name"].split()[0]] if len(p["name"].split()) > 1 else []):
            pat = re.compile(r"\b" + re.escape(v) + r"\b", re.I)
            text, k = pat.subn(label, text)
            n += k
    return text, n


def scan_text(text: str, hashes: dict, plain: list[dict] | None = None) -> list[str]:
    """Protected labels whose names are still present in text (the names themselves are never returned)."""
    hits = []
    for m in _CAND.finditer(text or ""):
        words = [re.sub(r"('s|’s|')$", "", w) for w in m.group(0).split()]
        for i in range(len(words)):
            for k in (1, 2, 3):
                if i + k <= len(words) and _h(" ".join(words[i:i + k])) in hashes:
                    hits.append(hashes[_h(" ".join(words[i:i + k]))])
    for p in plain or []:
        if re.search(r"\b" + re.escape(p["name"]) + r"\b", text or "", re.I):
            hits.append(p.get("redact_as") or p.get("role", "protected"))
    return hits


class RedactionLeak(RuntimeError):
    """A protected name is still present in an output file: the build fails."""


OUTPUTS = ("report.md", "record.md", "prospect.md", "graph.html", "leads.csv", "evidence.csv")


def scan(case, extra: dict[str, str] | None = None) -> dict:
    """Scan every output of the case (and extra {label: text}, e.g. the text drawn into the PDF).
    Returns {'checked': [...], 'leaks': {file: [labels]}, 'names_on_list': N}."""
    hashes = case.meta.get("redact_hashes") or {}
    plain = [p for p in case.meta.get("protected", []) if p.get("redact_as") or p.get("role")]
    res = {"checked": [], "leaks": {}, "names_on_list": len(hashes) + len(plain)}
    texts = {}
    for name in OUTPUTS:
        p = case.dir / name
        if p.exists():
            texts[name] = p.read_text(encoding="utf-8", errors="replace")
    for name, txt in (extra or {}).items():
        texts[name] = txt
    for name, txt in texts.items():
        res["checked"].append(name)
        hits = scan_text(txt, hashes, plain)
        if hits:
            res["leaks"][name] = sorted(set(hits))
    case.meta["redaction_scan"] = {"checked": res["checked"], "leaks": res["leaks"],
                                   "names_on_list": res["names_on_list"]}
    return res


def require_clean(case, extra: dict[str, str] | None = None) -> dict:
    res = scan(case, extra)
    if res["leaks"]:
        raise RedactionLeak("protected names still present in: " +
                            "; ".join(f"{k} ({', '.join(v)})" for k, v in res["leaks"].items()))
    return res
