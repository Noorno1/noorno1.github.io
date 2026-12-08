"""R4 (LeadChain v2): ONE redaction layer that every case writer passes through, and the final on-disk scan.

Retest 6 found protected names in tape/replay files, in URLs (news slugs such as /victim-name-murder/) and in the
scribe brief. Each writer had its own redaction call, and some had none. Now:

* store.safe_write and store.safe_append (used by every text writer of a case: leads.csv, evidence.csv, case.json,
  raw page text, requests.log, the tape index, the briefs, dossier.md, manifest.json, drafts, caches) call
  redaction.text() for any path inside a registered case folder. A writer cannot skip it.
* text() = the case's name redaction (hashed protected-name list) + URL redaction: inside every URL or path, a
  1-3 word slug that hashes to a protected name is replaced by "redacted".
* Protected people are stored as hashes only (store.add_person): case.json never holds their raw names.
* final_scan(case) walks EVERY file in the case folder (gz decompressed, PDFs by their text layer, binary media
  skipped), and reports protected names in prose and in URL slugs. Any hit fails the run with exit 3.
"""
from __future__ import annotations

import gzip
import re
import threading
from functools import lru_cache
from pathlib import Path

_REG: dict[str, object] = {}
_LOCK = threading.Lock()

URL_RE = re.compile(r"""(?:https?://|www\.)[^\s"'<>()\]|]+|(?<=["'(=])/[A-Za-z0-9][^\s"'<>()|]*""")
SLUG_SPLIT = re.compile(r"(%20|\+|[-_/.,;=&?#%:]+)")
TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".jsonl", ".html", ".htm", ".log", ".xml", ".svg", ".js", ".css",
                 ".body", ".tsv", ".yml", ".yaml", ""}
BINARY_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".mp4", ".mov", ".mp3",
                   ".wav", ".zip", ".ico", ".woff", ".woff2", ".ttf"}


def register(case) -> None:
    with _LOCK:
        _REG[str(Path(case.dir).resolve())] = case


def case_for(path: Path):
    p = str(Path(path).resolve())
    with _LOCK:
        best = None
        for d, c in _REG.items():
            if (p == d or p.startswith(d + "/")) and (best is None or len(d) > len(best[0])):
                best = (d, c)
    return best[1] if best else None


def _hashes(case) -> dict:
    return (getattr(case, "meta", None) or {}).get("redact_hashes") or {}


def _subject(case) -> list[str]:
    s = case.meta.get("subject", {})
    return [s.get("name", "")] + list(s.get("aliases", []) or [])


def _slug_label(hashes_key: tuple, words: tuple) -> str | None:
    return _slug_cached(hashes_key, words)


@lru_cache(maxsize=200_000)
def _slug_cached(hkey: tuple, words: tuple) -> str | None:
    import protect
    hashes = dict(hkey)
    return protect._lookup(hashes, " ".join(words))


def url(case, u: str) -> str:
    """A URL or path with every protected-name slug replaced by 'redacted'. Subject names are never replaced."""
    hashes = _hashes(case)
    if not u or not hashes:
        return u
    import protect
    hkey = tuple(sorted(hashes.items()))
    subj = _subject(case)
    parts = SLUG_SPLIT.split(u)  # words at even positions, separators at odd ones
    words = parts[0::2]
    out = list(words)
    i = 0
    while i < len(words):
        hit = 0
        for k in (3, 2, 1):
            if i + k > len(words):
                continue
            span = tuple(w for w in words[i:i + k])
            if not all(re.fullmatch(r"[A-Za-z][A-Za-z'’]{1,40}", w) for w in span):
                continue
            label = _slug_label(hkey, tuple(protect._plainword(w) for w in span))
            if label and not protect.is_subject_name(" ".join(span), subj):
                hit = k
                break
        if hit:
            for j in range(i, i + hit):
                out[j] = "redacted"
            i += hit
        else:
            i += 1
    res = []
    for j, w in enumerate(out):
        res.append(w)
        if 2 * j + 1 < len(parts):
            res.append(parts[2 * j + 1])
    return "".join(res)


def urls_in(case, s: str) -> str:
    if not s or not _hashes(case):
        return s
    return URL_RE.sub(lambda m: url(case, m.group(0)), s)


def text(case, s: str) -> str:
    """The one pass: protected names in prose, then protected-name slugs in every URL/path."""
    if not s:
        return s
    if not _hashes(case) and not [p for p in case.meta.get("protected", []) if p.get("name")]:
        return s
    import protect
    if _hashes(case):  # the subject is never protected (retest 4, A1): their own name words leave the list first
        protect.purge_subject(case.meta["redact_hashes"], _subject(case))
    out = []
    for line in s.split("\n"):
        out.append(_line(case, line))
    return "\n".join(out)


def _line(case, line: str) -> str:
    key = (id(case), len(_hashes(case)), line)
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    r = urls_in(case, case.redact_output(line))
    if len(_CACHE) > 100_000:
        _CACHE.clear()
    _CACHE[key] = r
    return r


_CACHE: dict = {}


def reredact_folder(case) -> int:
    """Before the final scan: every text file of the case (gz included) is redacted again with the FINAL list
    (names learned late in the run). Rewritten in place, without a backup: the earlier copy is the leak.
    Returns the number of files changed."""
    n = 0
    for p in sorted(Path(case.dir).rglob("*")):
        if not p.is_file() or p.suffix.lower() in BINARY_SUFFIXES:
            continue
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        gz = raw[:2] == b"\x1f\x8b"
        if gz:
            try:
                raw = gzip.decompress(raw)
            except (OSError, EOFError):
                continue
        if raw[:5] == b"%PDF-" or b"\x00" in raw[:2000]:
            continue
        old = raw.decode("utf-8", errors="replace")
        new = text(case, old)
        if new != old:
            data = new.encode("utf-8")
            p.write_bytes(gzip.compress(data) if gz else data)
            n += 1
    return n


# ---------------------------------------------------------------- final on-disk scan
def _file_text(p: Path) -> str | None:
    suf = p.suffix.lower()
    if suf in BINARY_SUFFIXES:
        return None
    try:
        raw = p.read_bytes()
    except OSError:
        return None
    if suf == ".gz" or raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError):
            return None
    if raw[:5] == b"%PDF-":
        from net import pdf_text
        return pdf_text(raw)
    if b"\x00" in raw[:2000]:
        return None
    return raw.decode("utf-8", errors="replace")


def scan_text(case, s: str) -> list[tuple[str, str]]:
    """[(label, exact string)] of protected names left in s: names in prose (protect.scan_hits) and protected-name
    slugs inside URLs/paths."""
    import protect
    hashes = _hashes(case)
    plain = [p for p in case.meta.get("protected", []) if p.get("name")]
    subj = _subject(case)
    hits = protect.scan_hits(s, hashes, plain, subj)
    if hashes:
        for m in URL_RE.finditer(s):
            u = m.group(0)
            if url(case, u) != u:
                hits.append(("[protected name in a URL]", u[:120]))
    return hits


def final_scan(case) -> dict:
    """Every file in the case folder. {'checked': n, 'leaks': {relpath: [labels]}, 'strings': {relpath: [..]}}.
    'strings' are for the console only: never written to disk."""
    res = {"checked": 0, "leaks": {}, "strings": {}}
    root = Path(case.dir)
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.name.endswith(".tmp-write"):
            continue
        t = _file_text(p)
        if t is None:
            continue
        res["checked"] += 1
        hits = scan_text(case, t)
        if hits:
            rel = str(p.relative_to(root))
            res["leaks"][rel] = sorted({h[0] for h in hits})
            res["strings"][rel] = sorted({h[1] for h in hits})[:10]
    return res
