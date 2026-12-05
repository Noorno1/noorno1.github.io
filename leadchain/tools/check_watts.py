#!/usr/bin/env python3
"""Acceptance check for the Watts record lookup (run after `./lc lookup ... Christopher Watts ...`).

  .venv/bin/python tools/check_watts.py [case-slug]      (default: christopher-watts-record)

PASS needs: identity-matched, verified material for the Weld County case, 2018 news coverage and the
Wikipedia article; every verified lead found by a name search identity-matched; namesakes listed under
"Possible namesakes (not this person)"; report and record sheet agreeing on the verified count.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from identity import parse_note  # noqa: E402
from store import Case, is_auto  # noqa: E402


def main(slug: str = "christopher-watts-record") -> int:
    c = Case(slug)
    c.recompute_statuses()
    ver = [l for l in c.leads.values() if l.status == "verified"]
    auto_ver = [l for l in ver if is_auto(l.found_by) and l.type in ("claim", "document", "mention", "media")]
    bad = [l for l in auto_ver if c.identity_of(l) != "matched"]
    text = lambda l: f"{l.summary} {l.source_url} {l.notes}"
    weld = [l for l in ver if re.search(r"(?i)weld", text(l))]
    news18 = [l for l in ver if l.source_tier == "T2" and re.search(r"2018", text(l))]
    wiki = [l for l in ver if "wikipedia.org/wiki/" in l.source_url]
    names = [l for l in c.leads.values() if l.status == "namesake?"]
    report = (c.dir / "report.md").read_text() if (c.dir / "report.md").exists() else ""
    sheet = (c.dir / "record.md").read_text() if (c.dir / "record.md").exists() else ""
    m = re.search(r"Verified: (\d+)", report)
    checks = [
        ("verified leads that are not identity-matched", not bad, f"{len(bad)}: " + "; ".join(l.lead_id for l in bad[:8])),
        ("Weld County case material verified", bool(weld), f"{len(weld)} lead(s)"),
        ("2018 news (T2) verified", bool(news18), f"{len(news18)} lead(s)"),
        ("Wikipedia article verified", bool(wiki), ", ".join(l.source_url for l in wiki) or "none"),
        ("report lists 'Possible namesakes (not this person)'", "## Possible namesakes (not this person)" in report, ""),
        ("record sheet lists 'Possible namesakes (not this person)'", "## Possible namesakes (not this person)" in sheet, ""),
        ("report verified count = leads.csv", bool(m) and int(m.group(1)) == len(ver), f"report {m.group(1) if m else '?'} vs {len(ver)}"),
    ]
    for label, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {label}  {detail}")
    print(f"verified={len(ver)} (identity-matched automated: {len(auto_ver) - len(bad)}), namesakes set aside={len(names)}")
    unavailable = c.meta.get("unavailable_sources") or {}
    if unavailable:
        print("sources unavailable during the run: " + ", ".join(unavailable))
    ok = all(x[1] for x in checks)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
