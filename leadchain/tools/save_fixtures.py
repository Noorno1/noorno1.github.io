#!/usr/bin/env python3
"""Save real article pages as extractor test fixtures (tests/fixtures/live/<domain>.html.gz).

The pages are the REDACTED HTML copies LeadChain keeps for every fetched page (raw/html/, script bodies emptied,
personal contact details and protected names removed), so nothing private is committed.

  # from a live case folder (after ./lc lookup ...):
  .venv/bin/python tools/save_fixtures.py --case christopher-watts-record \\
      --domains nzherald.co.nz cbsnews.com thedenverchannel.com people.com news24.com
  # or fetch pages directly (robots.txt and rate limits apply; logged to the case's raw/requests.log):
  .venv/bin/python tools/save_fixtures.py --case christopher-watts-record --url https://www.cbsnews.com/news/...

Then run: .venv/bin/python -m unittest tests.test_retest3_extractor  (every saved page must give > 3000 chars
containing the subject's surname).

lc evidence: save the answers the last `./lc evidence discover` received (cases/<slug>/evidence/http/: text answers
only, already redacted, no request headers, so no token or key) as tests/fixtures/evidence/http/. Then
`tools/check_watts_evidence.py --offline` and the tests run on the real answers instead of the simulated ones:
  .venv/bin/python tools/save_fixtures.py --case christopher-watts-record --evidence

Any case (U6, usefulness bench): without --domains, the domains are the case's own identity-matched or verified
T1/T2 pages that have an HTML copy. Fixtures for a case other than the Watts lookup go to tests/fixtures/live/<slug>/
(the extractor test reads only tests/fixtures/live/*.html.gz). --bundle copies the case's replay material (case.json,
leads.csv, raw/ text copies, raw/html/, raw/tape/, raw/requests.log; all redacted when saved) to
tests/fixtures/cases/<slug>/ so `tools/bench_replay.py tests/fixtures/cases/<slug>` runs without the Mac's cases/:
  .venv/bin/python tools/save_fixtures.py --case dalia-dippolito-record --bundle

An existing fixture is never overwritten unless --force or --refresh is given. --refresh replaces a fixture when the
case holds a different (newer) copy of the page, unless the new copy is itself unusable (subject's name missing,
under 3000 characters). Replaced files are kept in fixtures-backup/ (outside tests/, so no test ever reads them).
--out DIR writes somewhere else than tests/fixtures/live/. Every file written is printed.
"""
from __future__ import annotations

import argparse
import gzip
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tiers import registered_domain  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "live"
# a site that moved: pages saved under the new domain count for the old one
ALIASES = {"thedenverchannel.com": ["denver7.com"], "denver7.com": ["thedenverchannel.com"]}


def original_url(url: str) -> str:
    """A Wayback copy's original address (https://web.archive.org/web/2018.../https://site/x -> https://site/x)."""
    import re
    m = re.match(r"https?://web\.archive\.org/web/\d+[a-z_]*/(https?://.+)$", url)
    return m.group(1) if m else url


def _domains(d: str) -> set[str]:
    base = registered_domain("https://" + d)
    return {base} | {registered_domain("https://" + a) for a in ALIASES.get(base, [])}


def raw_index(case_dir: Path) -> list[dict]:
    """Every stored page of a case: url, original sha, its HTML copy (if any) and stored text length."""
    out = []
    for p in sorted((case_dir / "raw").glob("*.txt")):
        head, _, body = p.read_text(encoding="utf-8", errors="replace").partition("\n---\n")
        h = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
        if "URL" not in h:
            continue
        sha = h.get("SHA256_ORIGINAL", "")
        html = case_dir / "raw" / "html" / f"{sha[:12]}.html.gz"
        out.append({"url": h["URL"], "ctype": h.get("CONTENT_TYPE", ""), "sha": sha, "html": html if html.exists() else None,
                    "text_chars": len(body), "fetched": h.get("FETCHED_AT", ""), "file": p})
    return out


SURNAME = ""  # set by main(): the case subject's surname


def _broken(path: Path) -> bool:
    """An existing fixture written by an older version that redacted the subject's own name (retest 4, A1)."""
    if not SURNAME or not path.exists():
        return False
    from net import html_to_text
    try:
        text = html_to_text(gzip.decompress(path.read_bytes()).decode("utf-8", errors="replace"))[0]
    except (OSError, EOFError):
        return True
    return SURNAME not in text


BACKUP = ROOT / "fixtures-backup"  # outside tests/: tests never glob a backup


def backup_fixture(dest: Path) -> Path:
    """Copy an existing fixture to fixtures-backup/<path under tests/fixtures>.bak-YYYYMMDD-HHMMSS."""
    try:
        rel = dest.resolve().relative_to((ROOT / "tests" / "fixtures").resolve())
    except ValueError:
        rel = Path(dest.name)
    bak = BACKUP / rel.parent / (rel.name + ".bak-" + __import__("time").strftime("%Y%m%d-%H%M%S"))
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(dest, bak)
    print(f"  backed up {dest} -> {bak}")
    return bak


def stale(path: Path) -> bool:
    """A fixture the tests cannot use: unreadable, the subject's name missing (older redactor), or too short."""
    if _broken(path):
        return True
    if not SURNAME:
        return False
    from net import html_to_text
    text = html_to_text(gzip.decompress(path.read_bytes()).decode("utf-8", errors="replace"))[0]
    return len(text) < 3000 or text.count(SURNAME) < 5


def _same(a: Path, b: Path) -> bool:
    return a.exists() and b.exists() and a.read_bytes() == b.read_bytes()


def _write(src: Path, dest: Path, force: bool, refresh: bool = False) -> bool:
    if dest.exists() and not force:
        if _same(src, dest):
            print(f"  {dest} is already up to date")
            return False
        if _broken(dest) and not _broken(src):
            print(f"  {dest} exists but no longer contains the subject's name '{SURNAME}' (saved by an older "
                  f"version that redacted it): replacing it")
        elif refresh and not stale(src):
            print(f"  {dest} differs from the case's copy" + (" and is stale" if stale(dest) else "")
                  + ": replacing it (--refresh)")
        elif refresh:
            print(f"  {dest}: the case's copy is unusable (name missing or too short): kept the existing fixture")
            return False
        else:
            print(f"  {dest} exists: not overwritten (use --refresh to replace it with the case's newer copy, or "
                  f"--force; the old file is kept in fixtures-backup/)")
            return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        backup_fixture(dest)
    shutil.copy2(src, dest)
    return True


WATTS_SLUG = "christopher-watts-record"


def case_domains(case_dir: Path, limit: int = 8) -> list[str]:
    """Registered domains of the case's identity-matched or verified T1/T2 pages that have an HTML copy, most first."""
    import csv
    from collections import Counter
    good = set()
    p = case_dir / "leads.csv"
    if p.exists():
        with p.open(encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                if r.get("source_tier") in ("T1", "T2") and (r.get("status") == "verified"
                                                             or "identity=matched" in (r.get("notes") or "")):
                    good.add(r.get("source_url") or "")
    n = Counter(registered_domain(original_url(x["url"])) for x in raw_index(case_dir)
                if x["html"] and original_url(x["url"]) in good)
    return [d for d, _ in n.most_common(limit)]


def bundle(case_dir: Path, out: Path, force: bool = False) -> list[Path]:
    """The replay material of a case (already redacted when it was saved), checked again for protected names."""
    import protect
    from store import Case
    c = Case(case_dir.name, case_dir.parent)
    leaks = {k: v for k, v in protect.scan(c).get("leaks", {}).items() if k.startswith(("raw/", "case.json", "leads.csv"))}
    if leaks:
        print(f"refused: protected names found in {sorted(leaks)[:5]}; nothing copied")
        return []
    saved = []
    names = ["case.json", "leads.csv", "raw/requests.log"]
    files = [case_dir / n for n in names] + sorted((case_dir / "raw").glob("*.txt")) + \
        sorted((case_dir / "raw" / "html").glob("*")) + sorted((case_dir / "raw" / "tape").glob("*"))
    for src in files:
        if not src.is_file():
            continue
        dest = out / src.relative_to(case_dir)
        if dest.exists() and not force:
            print(f"  kept {dest} (exists; --force replaces it, the old file goes to fixtures-backup/)")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            backup_fixture(dest)
        shutil.copy2(src, dest)
        saved.append(dest)
    return saved


def from_case(case_dir: Path, domains: list[str], force: bool = False, refresh: bool = False) -> list[Path]:
    saved = []
    idx = raw_index(case_dir)
    for d in domains:
        want = _domains(d)
        pages = [x for x in idx if x["html"] and registered_domain(original_url(x["url"])) in want]
        if not pages:
            text_only = [x for x in idx if registered_domain(original_url(x["url"])) in want]
            print(f"  {d}: no stored HTML copy in {case_dir}/raw/html"
                  + (f" ({len(text_only)} page(s) stored as text only: fetched before this version)" if text_only
                     else " (the page was never fetched in this case)") + "; run the lookup again with this version")
            continue
        best = max(pages, key=lambda x: x["html"].stat().st_size)
        dest = OUT / f"{d}.html.gz"
        if _write(best["html"], dest, force, refresh):
            print(f"  wrote {dest} from {best['url']} ({dest.stat().st_size // 1024} KB compressed)")
            saved.append(dest)
    return saved


def from_urls(slug: str, urls: list[str], force: bool = False, refresh: bool = False) -> list[Path]:
    from net import Fetcher
    from store import Case
    c = Case(slug)
    f = Fetcher(c)
    saved = []
    for u in urls:
        r = f.get(u, purpose="test fixture")
        if r.status >= 400 or not r.raw.get("html_file"):
            print(f"  {u}: HTTP {r.status}, not saved")
            continue
        dest = OUT / f"{registered_domain(u)}.html.gz"
        if _write(c.dir / r.raw["html_file"], dest, force, refresh):
            print(f"  wrote {dest} from {u}; extractor gave {len(r.text)} chars")
            saved.append(dest)
    return saved


def evidence_answers(case_dir: Path, out: Path, force: bool = False, refresh: bool = False) -> list[Path]:
    """Copy cases/<slug>/evidence/http/ (index.json + *.body) to out. Refuses to overwrite without --force."""
    src = case_dir / "evidence" / "http"
    if not (src / "index.json").exists():
        print(f"  no recorded evidence answers in {src}: run ./lc evidence discover {case_dir.name} first")
        return []
    sys.path.insert(0, str(ROOT))
    from evidence.guard import SECRET_RE
    saved = []
    for p in sorted(src.iterdir()):
        if p.suffix not in (".json", ".body") or ".bak-" in p.name:
            continue
        if SECRET_RE.search(p.read_text(encoding="utf-8", errors="replace")):
            print(f"  {p.name}: contains a token-like string: not saved")
            continue
        dest = out / p.name
        if dest.exists() and _same(p, dest):
            continue
        if dest.exists() and not (force or refresh):
            print(f"  {dest} exists: not overwritten (use --refresh or --force; the old file is kept in "
                  f"fixtures-backup/)")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            backup_fixture(dest)
        shutil.copy2(p, dest)
        print(f"  wrote {dest}")
        saved.append(dest)
    return saved


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", required=True, help="case slug (cases/<slug>)")
    ap.add_argument("--domains", nargs="*", default=None,
                    help="domains to save (default: the case's matched or verified T1/T2 pages with an HTML copy)")
    ap.add_argument("--bundle", action="store_true",
                    help="copy the case's redacted replay material to tests/fixtures/cases/<slug>/ (for bench_replay)")
    ap.add_argument("--url", nargs="*", default=[])
    ap.add_argument("--force", action="store_true", help="replace existing fixtures (old files go to fixtures-backup/)")
    ap.add_argument("--refresh", action="store_true",
                    help="replace fixtures that differ from the case's newer copy (stale ones), backups outside tests/")
    ap.add_argument("--out", default="", help="write fixtures to this folder instead of tests/fixtures/live/")
    ap.add_argument("--evidence", action="store_true",
                    help="save the last lc evidence run's recorded answers to tests/fixtures/evidence/http/")
    a = ap.parse_args(argv)
    import json
    global OUT
    if a.out:
        OUT = Path(a.out).expanduser().resolve()
    import config
    case_dir = config.CASES_DIR / a.case
    if not (case_dir / "case.json").exists():
        print(f"no case at {case_dir}: run the ./lc lookup command first")
        return 2
    if a.bundle:
        out = Path(a.out).expanduser().resolve() if a.out else ROOT / "tests" / "fixtures" / "cases" / a.case
        saved = bundle(case_dir, out, a.force)
        print(f"{len(saved)} file(s) written to {out}" + (f"; replay: .venv/bin/python tools/bench_replay.py {out}"
                                                          if saved else ""))
        return 0 if saved else 1
    if not a.out and a.case != WATTS_SLUG:
        OUT = OUT / a.case  # the Watts extractor fixtures stay as they are
    if a.domains is None:
        a.domains = case_domains(case_dir)
        print(f"domains from the case's matched / verified T1-T2 pages: {', '.join(a.domains) or 'none'}")
    if a.evidence:
        out = Path(a.out).expanduser().resolve() if a.out else ROOT / "tests" / "fixtures" / "evidence" / "http"
        print(f"writing evidence fixtures to {out}")
        saved = evidence_answers(case_dir, out, a.force, a.refresh)
        print(f"{len(saved)} file(s) written")
        return 0 if saved else 1
    global SURNAME
    SURNAME = json.loads((case_dir / "case.json").read_text())["subject"]["name"].split()[-1]
    print(f"writing fixtures to {OUT}")
    saved = (from_urls(a.case, a.url, a.force, a.refresh) if a.url else
             from_case(case_dir, a.domains, a.force, a.refresh))
    from net import html_to_text
    surname = SURNAME
    for p in saved:
        text = html_to_text(gzip.decompress(p.read_bytes()).decode("utf-8", errors="replace"))[0]
        print(f"  check {p.name}: {len(text)} chars; subject's surname '{surname}' found {text.count(surname)} times")
    print(f"{len(saved)} file(s) written" + (": " + ", ".join(str(p) for p in saved) if saved else ""))
    return 0 if saved else 1


if __name__ == "__main__":
    sys.exit(main())
