"""Protected people: minors, victims' relatives and private witnesses (plain code, no LLM).

* detect(): names introduced in a page as a child ("Bella, 4,", "his daughters Bella and Celeste", "4-year-old
  Celeste"), a relative ("her father, Frank Smith", "Shanann's brother Frankie") or a private witness
  ("neighbour Nate Jones", "a friend, Anna Lee"), or an adult victim ("killed his wife, Shanann": "[victim]").
  A son or daughter is a child only with a sign of age; public officials (police, prosecutors, judges) never are.
* The redact list keeps only SHA-256 hashes of the folded name variants (full name, first name, and a surname
  that is not the subject's), with the label to show: "[child]", "[victim]", "[relative]", "[witness]". No protected name is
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

LABEL = {"minor": "[child]", "victim": "[victim]", "relative": "[relative]", "witness": "[witness]"}
RANK = {"minor": 4, "victim": 3, "relative": 2, "witness": 1}   # a stronger role wins when a name has several
_LABEL_RANK = {v: RANK[k] for k, v in LABEL.items()}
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
SPOUSE = r"wife|husband|spouse|partner|girlfriend|boyfriend|fianc[ée]e?"
KILLED = re.compile(r"(?i)\b(?:murder\w*|kill\w*|slain|slaying|strangl\w*|smother\w*|death|dead|bod(?:y|ies)|"
                    r"victims?|homicide|missing|remains)\b")
YOUNG = re.compile(r"(?i)\b(?:young|little|small|baby|babies|infant|toddlers?|kids|children|minors?|girls|boys)\b")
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
        if RANK[role] > RANK.get(found.get(name, ""), 0):
            found[name] = role
    t = " ".join(text.split())

    def sentence_at(i: int) -> str:
        a = max(t.rfind(". ", 0, i), 0)
        b = t.find(". ", i)
        return t[a:b if b > 0 else len(t)]
    # "Bella, 4," / "Celeste (3)" / "4-year-old Bella": a minor by age; an adult by age in a killing: a victim
    for m in re.finditer(r"\b(" + NAME + r"(?:\s" + NAME + r")?)\s*(?:,\s*|\()(\d{1,2})\s*(?:[,);]|\.(?:\s|$)|$)", t):
        if int(m.group(2)) < 18:
            add(m.group(1), "minor")
    for m in re.finditer(r"\b(\d{1,2})[- ]year[- ]old\s+(?:daughter\s+|son\s+|girl\s+|boy\s+)?(" + NAME + r"(?:\s" + NAME + r")?)", t):
        if int(m.group(1)) < 18:
            add(m.group(2), "minor")
    # "his (pregnant) wife, Shanann" in a killing: an adult victim (no age needed); otherwise a relative
    for m in re.finditer(r"\b" + OWNER + r"\s+(?:(?:pregnant|late|estranged|slain|murdered|missing)\s+)?((?i:" + SPOUSE +
                         r"))\s*,?\s+(" + NAME + r"(?:\s+" + NAME + r")?)", t):
        for n in _names_in(m.group(2)):
            add(n, "victim" if KILLED.search(sentence_at(m.start())) else "relative")
    # "victim Shanann Watts" / "the victims, Shanann ..."
    for m in re.finditer(r"\b(?i:victims?)\s*,?\s+(" + NAME + r"(?:\s+" + NAME + r")?)", t):
        for n in _names_in(m.group(1)):
            add(n, "victim")
    # "his daughters, Bella and Celeste" / "her father, Frank Rzucek" / "Shanann's brother Frankie". A son or
    # daughter is a CHILD only with a sign of age ("young", "baby", an age under 18 elsewhere on the page): an
    # adult daughter ("Frank Rzucek and his daughter Shanann") is a relative, never "[child]".
    for m in re.finditer(r"\b" + OWNER + r"\s+((?:\w+\s+){0,2})((?i:" + REL + r"))\s*,?\s+((?:" + NAME + r"(?:\s*,\s*\d{1,2}\s*,?)?"
                         r"(?:\s+" + NAME + r")?(?:\s*,\s*|\s+and\s+|\s+&\s+)?){1,4})", t):
        rel = m.group(2).lower()
        young = YOUNG.search(m.group(1) + " " + rel) or re.search(r",\s*\d{1,2}\b", m.group(3))
        role = "minor" if re.fullmatch(CHILD_REL, rel) and young else "relative"
        for n in _names_in(m.group(3)):
            add(n, role)
    # "Frank Rzucek, her father," (appositive after the name)
    for m in re.finditer(r"\b(" + NAME + r"\s" + NAME + r"),\s+" + OWNER + r"\s+((?:\w+\s+)?)(" + REL + r")\b", t):
        young = YOUNG.search(m.group(2) + " " + m.group(3))
        add(m.group(1), "minor" if re.fullmatch(CHILD_REL, m.group(3).lower()) and young else "relative")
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
            if k not in hashes or RANK[role] > _LABEL_RANK.get(hashes[k], 0):
                new += k not in hashes
                hashes[k] = LABEL[role]
    return new


# words that may stand before a protected name without being part of it
_TITLE = set("""Neighbor Neighbour Friend Witness Victim Officer Detective Agent Brother Sister Father Mother Aunt Uncle
Cousin Grandmother Grandfather Daughter Son Wife Husband Mr Mrs Ms Miss Dr Judge Sheriff Deputy Sergeant Captain
Lieutenant Trooper Reporter Lawyer Attorney""".split()) | _STOP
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
        hit = False
        while i < len(words):
            if hit and not re.match(r"\[", words[i]):  # "Shanann Cathryn Watts": the rest of the name goes too
                if re.match(r"(.+?)('s|’s|')$", words[i]) and out and out[-1].startswith("["):
                    out[-1] = out[-1].rstrip("'’s") + re.match(r".+?('s|’s|')$", words[i]).group(1)
                i += 1
                continue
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
                    # "Frank Rzucek" where only the surname is listed: the first name before it goes with it
                    if k == 1 and out and not hit and re.fullmatch(NAME, out[-1]) and out[-1] not in _TITLE:
                        out.pop()
                    out.append(label + suffix)
                    n += 1
                    i += k
                    hit = not suffix
                    break
            else:
                out.append(words[i])
                i += 1
        return " ".join(out)
    text = _CAND.sub(sub_run, text)
    # one token per person: "[child] [child] [relative]" -> "[child]" (the strongest label)
    text = re.sub(r"\[(?:child|victim|relative|witness)\](?:\s+\[(?:child|victim|relative|witness)\])+",
                  lambda m: max(re.findall(r"\[\w+\]", m.group(0)), key=lambda x: _LABEL_RANK.get(x, 0)), text)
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
