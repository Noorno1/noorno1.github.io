#!/usr/bin/env python3
"""Rerun the Watts record lookup OFFLINE against the simulated network in tests/watts_sim.py, score it against
the answer key, and write WATTS-RERUN.md. This is not a live run: for that, use on the Mac

  ./lc lookup --name "Christopher Watts" --alias "Chris Watts" --alias "Christopher Lee Watts" \\
      --dob 1985-05-16 --location "Frederick, Colorado"
  .venv/bin/python tools/check_watts.py

  .venv/bin/python tools/watts_offline_rerun.py [out.md]
"""
from __future__ import annotations

import json
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import check_watts  # noqa: E402
import config  # noqa: E402
import identity  # noqa: E402
import watts_sim  # noqa: E402


def _short(s: str, n: int = 110) -> str:
    s = " ".join((s or "").split()).replace("|", "/")
    return s if len(s) <= n else s[: n - 1] + "…"


def build(out: Path) -> int:
    key = json.loads(check_watts.DEFAULT_KEY.read_text())
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "CASES_DIR", Path(tmp)):
        c, stats = watts_sim.run(Path(tmp))
        res = check_watts.evaluate(c, key)
        leads = list(c.leads.values())
        status = Counter(l.status for l in leads)
        ver = sorted((l for l in leads if l.status == "verified"), key=lambda l: l.lead_id)
        possible = [l for l in leads if l.status == "namesake?"]
        blocked = [l for l in leads if "blocked/paywalled" in (l.notes or "")]
        archived = [l for l in leads if "wayback" in (l.notes or "") or "web.archive.org" in (l.source_url or "")]
        dead = [l for l in leads if l.status == "dead"]
        agreed = [l for l in ver if "verified by agreement" in (l.notes or "")]
        lines = [
            "# Watts rerun: OFFLINE SIMULATION",
            "",
            f"Generated {date.today().isoformat()} by `tools/watts_offline_rerun.py`.",
            "",
            "> **This is not a live run.** The build container can't reach the research sites. The full LeadChain",
            "> pipeline ran against `tests/watts_sim.py`, a simulated network of test pages that reproduces the",
            "> failures in the review: the BOP namesake 77281-510, a CourtListener Ohio namesake, 402/403/406/429",
            "> responses, 404/410 pages, a \"Read more\" related-stories list, \"wanted to\", a pre-plea \"convicted\",",
            "> \"could face\", and the victims' relatives' names. The local LLM was off, so the summary is the",
            "> plain-code timeline. Repeat the run live on the Mac with the commands at the end.",
            "",
            "## Headline",
            "",
            "| | Before (live review) | This rerun (simulated) |",
            "|---|---|---|",
            f"| Verified leads | 48 | {res['verified']} |",
            f"| Verified leads matching the answer key | 36 (75%) | {res['correct']} ({res['pct']:.0%}) |",
            f"| Wrong (including wrong person) | 11 | {len(res['wrong'])} |",
            f"| Wrong-person records verified | 1 (BOP 77281-510) | "
            f"{sum(1 for v in res['wrong'].values() if any(x.startswith('wrong person') for x in v))} |",
            f"| Total leads | 129 | {len(leads)} |",
            "",
            "The simulated network is smaller than the live web, so the totals are not comparable with the",
            "review. What matters is the share of verified leads that are correct.",
            "",
            "Leads by status: " + ", ".join(f"{k} {v}" for k, v in sorted(status.items())) + ".",
            "",
            "## Answer-key checks",
            "",
            "| Check | Result | Detail |",
            "|---|---|---|",
        ]
        for label, ok, detail in check_watts.structural(c) + res["checks"]:
            lines.append(f"| {label} | {'PASS' if ok else 'FAIL'} | {_short(detail, 140)} |")
        lines += ["", "## Key facts and the leads that verify them", "", "| Fact | Leads |", "|---|---|"]
        for label, found in res["facts"].items():
            lines.append(f"| {label} | {', '.join(l.lead_id for l in found[:8]) or '**missing**'} |")
        lines += ["", "## Namesakes: not the subject (rejected, kept, labelled)", "",
                  "| Lead | Source | Reason |", "|---|---|---|"]
        for l in sorted((l for l in leads if l.status == "not-subject"), key=lambda l: l.lead_id):
            lines.append(f"| {l.lead_id} | {_short(l.summary, 70)} | {identity.rejection_reason(l.notes)} |")
        if possible:
            lines += ["", "## Possible namesakes (one anchor or none; not used as facts)", "",
                      "| Lead | Source | Why it is not matched |", "|---|---|---|"]
            for l in sorted(possible, key=lambda l: l.lead_id):
                lines.append(f"| {l.lead_id} | {_short(l.summary, 70)} | {identity.reason_of(l.notes)} |")
        red = res["redaction"]
        lines += ["", "## Redaction scan", "",
                  f"- Outputs scanned: {', '.join(red['checked'])}.",
                  f"- Name variants on the hashed redact list (minors, the victims' relatives, the witness): "
                  f"{red['names_on_list']}.",
                  f"- Leaks: **{'none' if not red['leaks'] else red['leaks']}**.",
                  "- Any leak makes the build exit with code 3 (`leadchain.py` `_final_scan`).",
                  "", "## Fetching", "",
                  f"- Blocked or paywalled, kept open with the note \"blocked/paywalled – retry\": "
                  f"{', '.join(sorted({l.source_url.split('/')[2] for l in blocked if l.source_url})) or 'none'}.",
                  f"- Recovered from archive.org: {len(archived)} lead(s).",
                  f"- Dead (404/410 only): {', '.join(sorted({l.source_url.split('/')[2] for l in dead if l.source_url.startswith('http')})) or 'none'}.",
                  f"- Verified because 2+ independent reputable sources agree (Tier 2): {len(agreed)} lead(s).",
                  f"- Sources unavailable during the run: "
                  f"{', '.join(c.meta.get('unavailable_sources') or {}) or 'none'}.",
                  "", "## Verified leads", "",
                  "A verified lead means the source is about the subject (identity matched, or 2+ sources agree).",
                  "An event marked *possible* (\"could face\", \"if convicted\", or published before the plea) is",
                  "kept as context and is never counted as a fact.", "",
                  "| Lead | Tier | Event | Summary |", "|---|---|---|---|"]
        for l in ver:
            kv = check_watts._kv(l.notes)
            ev = kv.get("event") or ("fact: " + kv["fact"] if kv.get("fact") else l.found_by.split(":")[-1])
            if kv.get("certainty") == "possible":
                ev = f"*possible {ev}*"
            lines.append(f"| {l.lead_id} | {l.source_tier} | {ev} | {_short(l.summary)} |")
        lines += ["", "## Live rerun on the Mac", "", "```",
                  "cd ~/leadchain",
                  "./lc lookup --name \"Christopher Watts\" --alias \"Chris Watts\" --alias \"Christopher Lee Watts\" \\",
                  "    --dob 1985-05-16 --location \"Frederick, Colorado\" \\",
                  "    --court \"Weld County District Court\" --custody state --custody-state WI",
                  ".venv/bin/python tools/check_watts.py      # exit 0 = PASS against the answer key",
                  "```", "",
                  "`--court` and `--custody` are optional; LeadChain learns both from matched pages.",
                  "Pass them to make the BOP check reject federal records from the start.", ""]
        out.write_text("\n".join(lines))
        ok = all(x[1] for x in res["checks"])
    print(f"wrote {out}: verified={res['verified']} correct={res['correct']} ({res['pct']:.1%}) "
          f"{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "WATTS-RERUN.md"))
