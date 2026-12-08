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
  that is still present is a failure, and the build stops. Placeholders ("[victim]") are never counted; the exact
  string that failed is returned to the console only (scan_hits), never stored.
* The case SUBJECT is never protected (retest 4, A1): every token of the subject's name and aliases ("Christopher",
  "Chris", "Lee", "Watts") is on an allowlist. A protected person who shares the subject's surname is redacted by
  given name ("Shanann", "Shanann Watts") or by context ("Mrs. Watts", "the victim, Watts"); the bare surname is
  kept, and a sentence where it is ambiguous is marked for review instead of replaced.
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


def _plainword(s: str) -> str:
    """"Shan'ann" -> "Shanann" (apostrophe spellings hash the same)."""
    return re.sub(r"(?<=\w)['’](?=\w)", "", s or "")


def _lookup(hashes: dict, span: str) -> str | None:
    return hashes.get(_h(span)) or hashes.get(_h(_plainword(span)))


def subject_tokens(subject_names: list[str]) -> set[str]:
    """Allowlist: every token of the subject's name and aliases, folded, plus compact forms ("chriswatts")."""
    out = set()
    for n in subject_names or []:
        parts = [fold(_plainword(p)).strip(".,") for p in n.replace(".", " ").split()]
        out |= {p for p in parts if p}
        if len(parts) >= 2:
            out.add("".join(parts))
    return out


def is_subject_name(name: str, subject_names: list[str]) -> bool:
    """True when every word of name is a token of the subject's name/aliases ("Watts", "Chris Watts",
    "Christopher Lee")."""
    toks = subject_tokens(subject_names)
    words = [fold(_plainword(w)).strip(".,'’") for w in (name or "").split()]
    words = [re.sub(r"(?:'s|’s)$", "", w) for w in words if w]
    return bool(words) and all(w in toks for w in words)


def subject_hash_keys(subject_names: list[str]) -> set[str]:
    """Hash keys that would protect the subject: every token, every run of 1-3 tokens of each name or alias."""
    keys = set()
    for n in subject_names or []:
        parts = n.replace(".", " ").split()
        for i in range(len(parts)):
            for k in (1, 2, 3):
                if i + k <= len(parts):
                    keys.add(_h(" ".join(parts[i:i + k])))
    for t in subject_tokens(subject_names):
        keys.add(_h(t))
    return keys


def common_keys() -> set[str]:
    return {_h(w) for w in COMMON}


def clean_name(name: str) -> str:
    """The name with leading/trailing common words dropped ('The Nate Smith' -> 'Nate Smith'), or '' when what is
    left still holds a common word or is not written like a name ('The two' -> '', 'The Denver Post' -> '')."""
    words = [w for w in (name or "").split()]
    while words and (words[0] in COMMON or words[0].rstrip(".") in COMMON):
        words.pop(0)
    while words and (words[-1] in COMMON or words[-1].rstrip(".") in COMMON):
        words.pop()
    if not words or any(w in COMMON for w in words):
        return ""
    if not all(re.fullmatch(r"[A-Z][a-z][A-Za-z'’-]*", w) for w in words):
        return ""
    return " ".join(words)


def purge_subject(hashes: dict, subject_names: list[str]) -> int:
    """Drop redact-list entries that match the subject (a case written by an older version could hold "Watts" as
    "[victim]") or a common word ("The" as "[witness]": retest 5, F6). Returns how many entries were removed."""
    bad = [k for k in list(hashes) if k in subject_hash_keys(subject_names) or k in common_keys()]
    for k in bad:
        hashes.pop(k, None)
    return len(bad)


def _names_in(chunk: str) -> list[str]:
    """'Bella and Celeste' / 'Frank Rzucek' / 'Bella, 4, and Celeste, 3' -> names (1-2 capitalised words)."""
    out = []
    for m in re.finditer(r"(" + NAME + r")(?:\s+(" + NAME + r"))?", chunk):
        a, b = m.group(1), m.group(2)
        if a in _STOP:
            continue
        out.append(f"{a} {b}" if b and b not in _STOP else a)
    return out


def detect(text: str, subject_names: list[str], review: list | None = None) -> list[tuple[str, str]]:
    """[(name, role)] for minors, relatives and private witnesses named in text. role: minor|relative|witness.
    A name made only of the subject's own name tokens ("Watts", "Chris Watts") is never returned; when such a bare
    name was caught by a protected-person pattern, the sentence is appended to review (if given) instead."""
    if not text:
        return []
    subj = {fold(n) for n in subject_names} | {fold(n).split()[0] for n in subject_names if n.split()}
    found: dict[str, str] = {}
    t = " ".join(text.split())

    def add(name: str, role: str, at: int = -1):
        name = clean_name(" ".join(name.split()))  # a name match is required: "The two" is not a person
        if not name or fold(name) in subj or name in _STOP:
            return
        if is_subject_name(name, subject_names):
            if review is not None and at >= 0:
                sent = sentence_at(at).strip(" .")
                if sent and sent not in review:
                    review.append(sent)
            return
        if RANK[role] > RANK.get(found.get(name, ""), 0):
            found[name] = role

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
            add(n, "victim" if KILLED.search(sentence_at(m.start())) else "relative", m.start())
    # "pregnant with a son, Nico" / "their unborn son Nico": a minor
    for m in re.finditer(r"\b(?i:unborn|pregnant with (?:a |their |his |her )?)(?:\w+\s+)?(?i:son|daughter|baby|child)"
                         r"\s*,?\s+(?:named\s+)?(" + NAME + r")", t):
        add(m.group(1), "minor", m.start())
    # "victim Shanann Watts" / "the victims, Shanann ..."
    for m in re.finditer(r"\b(?i:victims?)\s*(?:,|:|\s(?i:were|was|are|is|included|named as))?\s+(" + NAME + r"(?:\s+" + NAME + r")?)", t):
        for n in _names_in(m.group(1)):
            add(n, "victim", m.start())
    # "his daughters, Bella and Celeste" / "her father, Frank Rzucek" / "Shanann's brother Frankie". A son or
    # daughter is a CHILD only with a sign of age ("young", "baby", an age under 18 elsewhere on the page): an
    # adult daughter ("Frank Rzucek and his daughter Shanann") is a relative, never "[child]".
    for m in re.finditer(r"\b" + OWNER + r"\s+((?:\w+\s+){0,2})((?i:" + REL + r"))\s*,?\s+((?:" + NAME + r"(?:\s*,\s*\d{1,2}\s*,?)?"
                         r"(?:\s+" + NAME + r")?(?:\s*,\s*|\s+and\s+|\s+&\s+)?){1,4})", t):
        rel = m.group(2).lower()
        young = YOUNG.search(m.group(1) + " " + rel) or re.search(r",\s*\d{1,2}\b", m.group(3))
        role = "minor" if re.fullmatch(CHILD_REL, rel) and young else "relative"
        for n in _names_in(m.group(3)):
            add(n, role, m.start())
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
    out = [name] if clean_name(name) else []
    subj_tokens = subject_tokens(subject_names)
    if len(parts) >= 2:
        if fold(_plainword(parts[0])) not in subj_tokens:
            out.append(parts[0])
        if fold(_plainword(parts[-1])) not in subj_tokens:
            out.append(parts[-1])
    if _plainword(name) != name:
        out += [_plainword(v) for v in out]
    return [v for v in dict.fromkeys(out) if v not in COMMON and len(v) > 2]


def context_key(surname: str) -> str:
    """Key for "Mrs. <surname>" / "the victim, <surname>" when a protected adult shares the subject's surname."""
    return _h("ctx:" + _plainword(surname))


def remember(case, found: list[tuple[str, str]]) -> int:
    """Add detected people to the case's hashed redact list. Returns how many variants were new."""
    if not found:
        return 0
    subj = [case.subject["name"]] + list(case.subject.get("aliases", []))
    hashes = case.meta.setdefault("redact_hashes", {})
    new = 0
    toks = subject_tokens(subj)
    for name, role in found:
        if is_subject_name(name, subj):
            continue
        parts = name.split()
        if len(parts) >= 2 and fold(_plainword(parts[-1])) in toks and role != "minor":
            k = context_key(parts[-1])
            if k not in hashes or RANK[role] > _LABEL_RANK.get(hashes[k], 0):
                hashes[k] = LABEL[role]
        for v in variants(name, subj):
            k = _h(v)
            if k not in hashes or RANK[role] > _LABEL_RANK.get(hashes[k], 0):
                new += k not in hashes
                hashes[k] = LABEL[role]
    purge_subject(hashes, subj)
    return new


# words that may stand before a protected name without being part of it
_TITLE = set("""Neighbor Neighbour Friend Witness Victim Officer Detective Agent Brother Sister Father Mother Aunt Uncle
Cousin Grandmother Grandfather Daughter Son Wife Husband Mr Mrs Ms Miss Dr Judge Sheriff Deputy Sergeant Captain
Lieutenant Trooper Reporter Lawyer Attorney""".split()) | _STOP
# capitalised words that are never a protected person's name on their own ("The two met in 2010": retest 5, F6)
COMMON = _TITLE | set("""This That These Those There Then When Where While After Before During Since Until Two Three
Four Five One Both Some Many Most All Any Each Every Other Another We You I Our Your My Not No Yes So If As To Than
Update Updated Read More Watch Share Related Photo Video Image Advertisement Click Subscribe Sign Here What Who Why
How Which Today Yesterday Tomorrow Now Later Also However Meanwhile According Lawyers Officials Family Families
Prosecution Defense Defence Jury Jurors Times Post Tribune Herald Daily""".split())
_CAND = re.compile(r"[A-Z][\w'’-]*(?:\s+[A-Z][\w'’-]*){0,2}")
# a shared surname is protected only in these contexts ("Mrs. Watts", "the victim, Watts", "victims Watts")
_CTX = re.compile(r"\b((?:Mrs|Ms|Miss)\.?\s+|(?i:the\s+)?(?i:victims?)\s*,?\s+)([A-Z][\w'’-]+?)((?:'s|’s|')?)(?![\w'’-])")


def _ctx_sub(text: str, hashes: dict) -> tuple[str, int]:
    n = 0

    def f(m):
        nonlocal n
        label = hashes.get(context_key(m.group(2)))
        if not label:
            return m.group(0)
        n += 1
        lead = "" if re.match(r"(?:Mrs|Ms|Miss)", m.group(1)) else m.group(1)
        return lead + label + m.group(3)
    return _CTX.sub(f, text), n


def redact(text: str, hashes: dict, plain: list[dict] | None = None) -> tuple[str, int]:
    """Replace hashed (and plain add-person) protected names. Returns (text, replacements)."""
    if not text or not (hashes or plain):
        return text, 0
    text, n = _ctx_sub(text, hashes or {})

    def sub_run(m):
        nonlocal n
        parts = re.split(r"(\s+)", m.group(0))
        words, seps = parts[0::2], parts[1::2] + [""]  # seps[i] follows words[i]: kept as written (newlines too)
        out, i = [], 0  # out: [text, separator after it]
        hit = False
        while i < len(words):
            # "Shanann Cathryn Watts": the rest of the name goes too (same line only)
            if hit and not re.match(r"\[", words[i]) and "\n" not in seps[i - 1]:
                if re.match(r"(.+?)('s|’s|')$", words[i]) and out and out[-1][0].startswith("["):
                    out[-1][0] = out[-1][0].rstrip("'’s") + re.match(r".+?('s|’s|')$", words[i]).group(1)
                out[-1][1] = seps[i]
                i += 1
                continue
            hit = False
            for k in (3, 2, 1):
                if i + k > len(words) or any("\n" in x for x in seps[i:i + k - 1]):
                    continue
                span = words[i:i + k]
                suffix = ""
                last = span[-1]
                mm = re.match(r"(.+?)('s|’s|')$", last)
                if mm:
                    span = span[:-1] + [mm.group(1)]
                    suffix = mm.group(2)
                label = _lookup(hashes, " ".join(span)) if not (k == 1 and span[0] in COMMON) else None
                if label:
                    # "Frank Rzucek" where only the surname is listed: the first name before it goes with it
                    if k == 1 and out and re.fullmatch(NAME, out[-1][0]) and out[-1][0] not in _TITLE \
                            and "\n" not in out[-1][1]:
                        out.pop()
                    out.append([label + suffix, seps[i + k - 1]])
                    n += 1
                    i += k
                    hit = not suffix
                    break
            else:
                out.append([words[i], seps[i]])
                i += 1
        return "".join(w + sp for w, sp in out)

    text = _CAND.sub(sub_run, text)
    # one token per person: "[child] [child] [relative]" -> "[child]" (the strongest label)
    text = re.sub(r"\[(?:child|victim|relative|witness)\](?:\s+\[(?:child|victim|relative|witness)\])+",
                  lambda m: max(re.findall(r"\[\w+\]", m.group(0)), key=lambda x: _LABEL_RANK.get(x, 0)), text)
    for p in plain or []:
        if not p.get("name"):
            continue
        label = p.get("redact_as") or LABEL.get(p.get("role"), "[protected]")
        for v in [p["name"]] + ([p["name"].split()[0]] if len(p["name"].split()) > 1 else []):
            pat = re.compile(r"\b" + re.escape(v) + r"\b", re.I)
            text, k = pat.subn(label, text)
            n += k
    return text, n


_PLACEHOLDER = re.compile(r"\[[^\[\]\n]{1,40}\]")


def scan_hits(text: str, hashes: dict, plain: list[dict] | None = None,
              subject_names: list[str] | None = None) -> list[tuple[str, str]]:
    """[(label, exact string)] for protected names still present in text. Placeholder tokens ("[victim]",
    "[child victim]") are blanked first, so they never count; subject names never count."""
    text = _PLACEHOLDER.sub(" ", text or "")
    hits = []
    for m in _CTX.finditer(text):
        label = hashes.get(context_key(m.group(2)))
        if label:
            hits.append((label, m.group(0).strip()))
    for m in _CAND.finditer(text):
        words = [re.sub(r"('s|’s|')$", "", w) for w in m.group(0).split()]
        for i in range(len(words)):
            for k in (1, 2, 3):
                if i + k > len(words):
                    continue
                span = " ".join(words[i:i + k])
                label = _lookup(hashes, span)
                if label and not (subject_names and is_subject_name(span, subject_names)):
                    hits.append((label, span))
    for p in plain or []:
        if not p.get("name"):
            continue
        m = re.search(r"\b" + re.escape(p["name"]) + r"\b", text, re.I)
        if m:
            hits.append((p.get("redact_as") or p.get("role", "protected"), m.group(0)))
    return hits


def scan_text(text: str, hashes: dict, plain: list[dict] | None = None) -> list[str]:
    """Protected labels whose names are still present in text (the names themselves are not returned)."""
    return [label for label, _ in scan_hits(text, hashes, plain)]


class RedactionLeak(RuntimeError):
    """A protected name is still present in an output file: the build fails."""


OUTPUTS = ("report.md", "record.md", "prospect.md", "graph.html", "leads.csv", "evidence.csv", "EVIDENCE.md",
           "evidence_items.csv", "manifest.json")
# lc evidence: request drafts, the evidence pack, and the sidecar of every fetched file
OUTPUT_GLOBS = ("drafts/*.md", "evidence-pack/*.md", "evidence-pack/*.csv", "evidence-pack/*.json",
                "evidence/raw/*.json")


def scan(case, extra: dict[str, str] | None = None) -> dict:
    """Scan every output of the case (and extra {label: text}, e.g. the text drawn into the PDF).
    Returns {'checked': [...], 'leaks': {file: [labels]}, 'strings': {file: [exact strings]}, 'names_on_list': N}.
    'strings' is for the console only; it is never written to case.json."""
    subj = [case.subject["name"]] + list(case.subject.get("aliases", []))
    hashes = case.meta.get("redact_hashes") or {}
    purge_subject(hashes, subj)
    plain = [p for p in case.meta.get("protected", []) if p.get("redact_as") or p.get("role")]
    res = {"checked": [], "leaks": {}, "strings": {}, "names_on_list": len(hashes) + len(plain)}
    texts = {}
    for name in OUTPUTS:
        p = case.dir / name
        if p.exists():
            texts[name] = p.read_text(encoding="utf-8", errors="replace")
    for g in OUTPUT_GLOBS:
        for p in sorted(case.dir.glob(g)):
            if ".bak-" not in p.name:
                texts[str(p.relative_to(case.dir))] = p.read_text(encoding="utf-8", errors="replace")
    # the replay tape (retest 5, F5): answers are stored redacted; the scan proves it
    import gzip
    for p in sorted((case.dir / "raw" / "tape").glob("*")) if (case.dir / "raw" / "tape").is_dir() else []:
        try:
            raw = p.read_bytes()
            texts[str(p.relative_to(case.dir))] = (gzip.decompress(raw) if p.suffix == ".gz" else raw).decode(
                "utf-8", errors="replace")
        except (OSError, EOFError):
            continue
    for name, txt in (extra or {}).items():
        texts[name] = txt
    for name, txt in texts.items():
        res["checked"].append(name)
        hits = scan_hits(txt, hashes, plain, subj)
        if hits:
            res["leaks"][name] = sorted({lab for lab, _ in hits})
            res["strings"][name] = sorted({st for _, st in hits})
    case.meta["redaction_scan"] = {"checked": res["checked"], "leaks": res["leaks"],
                                   "names_on_list": res["names_on_list"]}
    return res


def require_clean(case, extra: dict[str, str] | None = None) -> dict:
    res = scan(case, extra)
    if res["leaks"]:
        raise RedactionLeak("protected names still present in: " +
                            "; ".join(f"{k} ({', '.join(v)}: {', '.join(repr(x) for x in res['strings'].get(k, []))})"
                                      for k, v in res["leaks"].items()))
    return res
