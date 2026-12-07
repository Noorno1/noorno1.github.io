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


def from_case(case_dir: Path, domains: list[str]) -> list[Path]:
    saved = []
    idx = raw_index(case_dir)
    for d in domains:
        pages = [x for x in idx if x["html"] and registered_domain(x["url"]) == registered_domain("https://" + d)]
        if not pages:
            print(f"  {d}: no stored HTML copy in {case_dir}/raw/html (fetch the case again with this version)")
            continue
        best = max(pages, key=lambda x: x["html"].stat().st_size)
        OUT.mkdir(parents=True, exist_ok=True)
        dest = OUT / f"{d}.html.gz"
        if dest.exists():
            shutil.copy2(dest, dest.with_name(dest.name + ".bak-" + __import__("time").strftime("%Y%m%d-%H%M")))
        shutil.copy2(best["html"], dest)
        print(f"  {d}: {best['url']} -> {dest} ({dest.stat().st_size // 1024} KB compressed)")
        saved.append(dest)
    return saved


def from_urls(slug: str, urls: list[str]) -> list[Path]:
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
        OUT.mkdir(parents=True, exist_ok=True)
        dest = OUT / f"{registered_domain(u)}.html.gz"
        shutil.copy2(c.dir / r.raw["html_file"], dest)
        print(f"  {u} -> {dest}; extractor gave {len(r.text)} chars")
        saved.append(dest)
    return saved


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", required=True, help="case slug (cases/<slug>)")
    ap.add_argument("--domains", nargs="*", default=["nzherald.co.nz", "cbsnews.com", "thedenverchannel.com",
                                                     "people.com", "news24.com"])
    ap.add_argument("--url", nargs="*", default=[])
    a = ap.parse_args(argv)
    import config
    case_dir = config.CASES_DIR / a.case
    saved = from_urls(a.case, a.url) if a.url else from_case(case_dir, a.domains)
    from net import html_to_text
    for p in saved:
        text = html_to_text(gzip.decompress(p.read_bytes()).decode("utf-8", errors="replace"))[0]
        print(f"  check {p.name}: {len(text)} chars")
    return 0 if saved else 1


if __name__ == "__main__":
    sys.exit(main())
