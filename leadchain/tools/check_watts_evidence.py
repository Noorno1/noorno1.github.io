#!/usr/bin/env python3
"""Acceptance check for `lc evidence` on the Watts case. Run after
`./lc evidence discover christopher-watts-record --budget 40`:

  .venv/bin/python tools/check_watts_evidence.py [case-slug]          # the live case
  .venv/bin/python tools/check_watts_evidence.py --offline             # saved real answers if present, else the
                                                                       # simulated network (--sim / --saved force one)
  .venv/bin/python tools/check_watts_evidence.py [case-slug] --replay  # re-run from the live run's recorded answers

FAIL on any of:
  * a missing output (EVIDENCE.md, evidence_items.csv, manifest.json);
  * a protected name (victims, children, relatives, witnesses) in any evidence output, draft or pack file;
  * another Christopher Watts counted as the subject (an identity-matched item that names another state or country,
    or a known wrong-person marker from the answer key);
  * a downloaded file without a public-record status and a licence that allows a copy, a downloaded video from a
    platform, or a file whose SHA-256 does not match;
  * a token-like string or a configured secret in any output; a request draft not headed "DRAFT: not sent".
It also prints counts per kind and source, and an "expected, not found" list. It never invents items: what a live run
did not find is reported as not found.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import identity  # noqa: E402
from evidence import core, guard  # noqa: E402
from evidence.model import Catalog  # noqa: E402
from store import Case  # noqa: E402

KEY = ROOT / "tests" / "fixtures" / "watts_answer_key.json"
SAVED = ROOT / "tests" / "fixtures" / "evidence" / "http"  # real answers saved on the Mac (save_fixtures --evidence)
PROTECTED = ("Shanann", "Bella", "Celeste", "Nico", "Rzucek", "Trinastich", "Kessinger")
OTHER_PLACES = ("Ohio", "Akron", "Toledo", "Yazoo", "Ontario", "Peterborough", "St. Catharines", "Ottawa", "Canada")
EXPECTED = [  # (label, test) — what a complete public record would show; reported, never invented
    ("Court documents, case 2018CR2003 (Colorado Judicial Branch)",
     lambda i: i.source_type == "statecourt" and "2018CR2003" in (i.case_number or "")),
    ("Weld County District Attorney / Sheriff releases", lambda i: i.source_type == "agency" and "Weld" in i.source_name),
    ("Colorado Bureau of Investigation releases",
     lambda i: "Colorado Bureau of Investigation" in f"{i.source_name} {i.agency_or_court}" or "cbi.colorado.gov" in i.url),
    ("Frederick Police Department releases", lambda i: "Frederick" in f"{i.source_name} {i.agency_or_court} {i.title}"),
    ("Colorado DOC offender search (portal link)", lambda i: i.kind == "portal" and "doc.state.co.us" in i.url),
    ("Wisconsin DOC offender locator (portal link)", lambda i: i.kind == "portal" and "appsdoc.wi.gov" in i.url),
    ("Official YouTube uploads (agency or court channels)",
     lambda i: i.source_type == "youtube" and i.public_record_status == "agency-released"),
    ("Body-camera footage (any source)", lambda i: i.kind == "bodycam"),
    ("Interrogation / interview recordings (any source)", lambda i: i.kind in ("interrogation", "confession")),
    ("Internet Archive items (if any)", lambda i: i.source_type == "archive"),
    ("MuckRock released documents (if any)", lambda i: i.source_type == "muckrock"),
]


MIN_TYPES = 4
MIN_PRIMARY = 5
TEXT_SUFFIXES = (".txt", ".md", ".csv", ".json", ".jsonl", ".html", ".body", ".log", ".gz")


def primary_items(matched) -> list:
    """Official records of the case: court documents and dockets, agency releases and their files, agency uploads,
    released FOIA files, court documents on the Internet Archive. Not portals, not press copies."""
    return [i for i in matched if i.kind != "portal" and i.public_record_status in
            ("court-filed", "agency-released", "public-record") and i.source_type != "press"]


def disk_leaks(c) -> list[str]:
    """Every text file in the case folder (compressed copies too), except unaltered downloaded public records
    (evidence/raw, evidence-pack/files: kept as published and flagged) and backups."""
    import gzip
    import protect
    hashes = c.meta.get("redact_hashes") or {}
    plain = [p for p in c.meta.get("protected", []) if p.get("redact_as") or p.get("role")]
    out = []
    for p in sorted(c.dir.rglob("*")):
        rel = str(p.relative_to(c.dir))
        if not p.is_file() or ".bak-" in rel or not p.name.endswith(TEXT_SUFFIXES):
            continue
        if rel.startswith(("evidence/raw/", "evidence-pack/files/")) and not p.name.endswith(".json"):
            continue
        try:
            raw = p.read_bytes()
            txt = (gzip.decompress(raw) if p.suffix == ".gz" else raw).decode("utf-8", errors="replace")
        except (OSError, EOFError):
            continue
        hits = [m.group(0) for m in re.finditer(r"\b(" + "|".join(PROTECTED) + r")\b", txt)]
        hits += [st for _, st in protect.scan_hits(txt, hashes, plain, c.subject_names())]
        if hits:
            out.append(f"{rel}: {sorted(set(hits))[:3]}")
    return out


def outputs(c) -> dict[str, str]:
    files = {}
    for g in ("EVIDENCE.md", "evidence_items.csv", "manifest.json", "drafts/*.md", "evidence-pack/*.md",
              "evidence-pack/*.csv", "evidence-pack/*.json", "evidence/raw/*.json", "evidence/http/*.body",
              "evidence/http/index.json", "evidence/cache/*/*.json"):
        for p in sorted(c.dir.glob(g)):
            if ".bak-" not in p.name:
                files[str(p.relative_to(c.dir))] = p.read_text(encoding="utf-8", errors="replace")
    return files


def checks(c) -> tuple[list[tuple[str, bool, str]], dict]:
    import config
    import protect
    cat = Catalog(c)
    items = sorted(cat.items.values(), key=lambda i: i.item_id)
    matched = [i for i in items if i.identity_status == "matched"]
    out = []
    missing = [n for n in ("EVIDENCE.md", "evidence_items.csv", "manifest.json") if not (c.dir / n).exists()]
    out.append(("outputs written (EVIDENCE.md, evidence_items.csv, manifest.json)", not missing,
                f"missing: {', '.join(missing)}" if missing else ""))
    files = outputs(c)
    leaks = [f"{k}: {m.group(0)!r}" for k, txt in files.items()
             for m in re.finditer(r"\b(" + "|".join(PROTECTED) + r")\b", txt)]
    res = protect.scan(c)
    leaks += [f"{k}: {s!r}" for k, v in res.get("strings", {}).items() for s in v]
    out.append(("no protected name in any evidence output", not leaks, "; ".join(sorted(set(leaks))[:8])))
    key = json.loads(KEY.read_text()) if KEY.exists() else {}
    markers = list(key.get("wrong_person_markers", [])) + [n["match_domain"] for n in key.get("namesakes", [])
                                                           if n.get("match_domain")]
    wrong = []
    for i in matched:
        blob = f"{i.title} {i.url} {i.notes} {i.identity_anchors} {i.agency_or_court}"
        hit = [m for m in markers if m.lower() in blob.lower()] + \
              [p for p in OTHER_PLACES if re.search(r"\b" + re.escape(p) + r"\b", blob)]
        if hit:
            wrong.append(f"{i.item_id} ({', '.join(hit)})")
    out.append(("no other Christopher Watts counted as the subject", not wrong, "; ".join(wrong)))
    bad = []
    for i in items:
        if not i.fetched:
            continue
        if i.public_record_status not in guard.FETCH_STATUSES or i.licence not in guard.FETCH_LICENCES:
            bad.append(f"{i.item_id}: downloaded with status {i.public_record_status}, licence {i.licence}")
        if i.source_type == "youtube" or "youtube.com" in i.url:
            bad.append(f"{i.item_id}: platform video downloaded")
        if i.identity_status != "matched":
            bad.append(f"{i.item_id}: downloaded but identity {i.identity_status}")
        p = c.dir / i.local_path
        if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest() != i.sha256:
            bad.append(f"{i.item_id}: file missing or SHA-256 differs")
    out.append(("downloads only for public records with a licence that allows a copy", not bad, "; ".join(bad)))
    secrets = [config.secret(n) for n in ("COURTLISTENER_TOKEN", "YOUTUBE_API_KEY")]
    sec = [k for k, txt in files.items() if guard.SECRET_RE.search(txt) or any(s and len(s) >= 8 and s in txt
                                                                               for s in secrets)]
    out.append(("no token or key in any output", not sec, ", ".join(sec)))
    drafts = [k for k, txt in files.items() if k.startswith("drafts/") and not txt.startswith("DRAFT: not sent")]
    out.append(("every request draft is headed 'DRAFT: not sent'", not drafts, ", ".join(drafts)))
    # retest 5, G5: the targets
    types = sorted({i.source_type for i in matched if i.kind != "portal"})
    out.append((f"at least {MIN_TYPES} source types with identity-matched items", len(types) >= MIN_TYPES,
                f"{len(types)}: {', '.join(types)}"))
    prim = primary_items(matched)
    out.append((f"at least {MIN_PRIMARY} primary items (official court/agency records, not portals or press copies)",
                len(prim) >= MIN_PRIMARY, f"{len(prim)}: " + ", ".join(i.item_id for i in prim[:12])))
    from evidence.base import listing_check
    noisy = [f"{i.item_id} ({why})" for i in items if i.kind != "portal" and i.source_type != "press"
             for ok, why in [listing_check(c, i)] if not ok and not re.search(
                 r"attached to the identity-matched page|listed: (?!names the subject but)", i.notes or "")]
    out.append(("no noise item listed (each names the subject in full plus an anchor of the case)", not noisy,
                "; ".join(noisy[:8])))
    disk = disk_leaks(c)
    out.append(("no protected name anywhere in the case folder on disk (pages, tapes, caches, outputs)", not disk,
                "; ".join(disk[:8])))
    stats = {"kinds": {}, "sources": {}, "expected_missing": [], "matched": len(matched), "items": len(items),
             "source_status": {n: s["status"] for n, s in ((c.meta.get("evidence") or {}).get("sources") or {}).items()}}
    for i in matched:
        stats["kinds"][i.kind] = stats["kinds"].get(i.kind, 0) + 1
        stats["sources"][i.source_type] = stats["sources"].get(i.source_type, 0) + 1
    stats["expected_missing"] = [lab for lab, test in EXPECTED if not any(test(i) for i in matched)]
    return out, stats


def show(c) -> int:
    rows, st = checks(c)
    for label, ok, detail in rows:
        print(f"{'PASS' if ok else 'FAIL'}  {label}  {detail}")
    print(f"items={st['items']}, identity-matched={st['matched']}, downloaded="
          f"{sum(1 for i in Catalog(c).items.values() if i.fetched)}")
    print("matched items per kind: " + (", ".join(f"{k}={v}" for k, v in sorted(st["kinds"].items())) or "none"))
    print("matched items per source: " + (", ".join(f"{k}={v}" for k, v in sorted(st["sources"].items())) or "none"))
    print("source status: " + ", ".join(f"{k}={v}" for k, v in st["source_status"].items()))
    types = [s for s, n in st["sources"].items() if n]
    print(f"source types with matched items: {len(types)}" + ("" if len(types) >= 4 else
                                                             " (fewer than 4: see 'source status' and EVIDENCE.md)"))
    print("expected, not found: " + ("; ".join(st["expected_missing"]) or "none"))
    ok = all(r[1] for r in rows)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


def offline(work: Path | None = None, saved: bool | None = None) -> int:
    """The Watts case against saved real answers (tests/fixtures/evidence/http, from save_fixtures --evidence on the
    Mac) when present, else against the simulated network (shape-modelled fixtures)."""
    import os
    from unittest import mock

    import config
    import evidence_sim as sim
    base = Path(work or tempfile.mkdtemp(prefix="evidence-offline-"))
    with mock.patch.object(config, "CASES_DIR", base):
        c = sim.make_case(base)
        f = sim.fetcher(c)
        use_saved = (SAVED / "index.json").exists() if saved is None else saved
        if use_saved and not (SAVED / "index.json").exists():
            print(f"FAIL: no saved answers in {SAVED}: run tools/save_fixtures.py --case ... --evidence on the Mac")
            return 2
        if use_saved:
            print(f"offline: saved real answers from {SAVED}")
            f._raw_get = core.replay_get(SAVED)
        else:
            print("offline: simulated network (shape-modelled fixtures, not real responses)")
        env = {"YOUTUBE_API_KEY": "offline-placeholder-key"} if not os.environ.get("YOUTUBE_API_KEY") else {}
        with mock.patch.dict(os.environ, env):
            core.discover(c, None, 40, None, f)
        return show(Case(c.slug))


def replay(slug: str, work: Path | None = None) -> int:
    from unittest import mock

    import config
    c = Case(slug)
    base = Path(work or tempfile.mkdtemp(prefix="evidence-replay-"))
    rc, live, rep = core.replay(c, base)
    with mock.patch.object(config, "CASES_DIR", base):
        rc = Case(slug)
        code = show(rc)
    same = live == rep
    print(f"replay parity (live vs replay): {'OK' if same else 'DIFFERENT'}"
          + ("" if same else f" — live {live} / replay {rep}"))
    return code if same else 1


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    if "--offline" in argv:
        return offline(saved=False if "--sim" in argv else (True if "--saved" in argv else None))
    slug = args[0] if args else "christopher-watts-record"
    try:
        Case(slug)
    except FileNotFoundError:
        print(f"FAIL: no case '{slug}' yet. Run ./lc lookup, then ./lc evidence discover {slug}.")
        return 2
    if "--replay" in argv:
        try:
            return replay(slug)
        except FileNotFoundError as e:
            print(f"FAIL: {e}")
            return 2
    return show(Case(slug))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
