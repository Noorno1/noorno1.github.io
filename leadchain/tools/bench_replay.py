#!/usr/bin/env python3
"""U6 (usefulness bench): replay ANY live case into cases/<slug>-replay/ and compare it lead by lead.

    .venv/bin/python tools/bench_replay.py <slug>

No network: every answer comes from the live case's replay tape (raw/tape/: redacted responses, errors and
refusals in the order the live run saw them) and Qwen's recorded answers (raw/tape/llm.jsonl). The current code runs
the same steps the live run did: the record lookup (`./lc lookup`, crime profile) and/or `./lc expand` (any profile,
e.g. the sales prospect), with the live run's date, budget, extractor and any time cut.

Parity is exact: every lead (id, status, type, source, summary) must be the same. Exit 0 identical, 1 different,
2 no case or no tape. There is no answer key here: the bench's gold keys live outside the repository.
An existing cases/<slug>-replay/ is moved aside (cases/<slug>-replay.bak-YYYYMMDD-HHMM), never deleted.
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import config  # noqa: E402
import identity  # noqa: E402
from check_watts import _live_leads, _replay_network, align_ids, counts, restore_decisions  # noqa: E402
from store import Case  # noqa: E402


def lead_rows(leads) -> dict:
    return {l["lead_id"] if isinstance(l, dict) else l.lead_id:
            tuple((l.get(k) if isinstance(l, dict) else getattr(l, k)) or "" for k in
                  ("status", "type", "source_url", "summary")) for l in leads}


def make_replay_case(live: dict, case_dir: Path, base: Path) -> Case:
    subj, biz = live.get("subject", {}), live.get("business") or {}
    keep = ("court", "judge", "facility", "custody", "custody_state", "sentence")
    c = Case.create(subj["name"], live.get("profile", "crime"), case_name=live.get("case_name", ""),
                    aliases=subj.get("aliases", []), usernames=subj.get("usernames", []), dob=subj.get("dob", ""),
                    age_range=subj.get("age_range", ""), location=subj.get("location", ""),
                    employer=subj.get("employer", ""), role=subj.get("role", ""), company=biz.get("name", ""),
                    domain=biz.get("domain", ""), slug=f"{case_dir.name}-replay", base=base,
                    country=subj.get("country", ""), case_numbers=subj.get("case_numbers", []),
                    **{k: subj[k] for k in keep if subj.get(k)})
    for k in ("people", "protected", "redact_hashes", "run_date", "record_budget", "extractor", "time_cut",
              "expand_params"):
        if live.get(k) is not None:
            c.meta[k] = json.loads(json.dumps(live[k]))
    c.meta["replay_of"] = str(case_dir)
    c.save()
    return c


def replay(slug_or_dir: str, base: Path | None = None) -> int:
    base = Path(base or config.CASES_DIR)
    case_dir = Path(slug_or_dir)
    if not (case_dir / "case.json").exists():
        case_dir = base / slug_or_dir
    if not (case_dir / "case.json").exists():
        print(f"FAIL: no case at {case_dir}. Run the live command first; it creates the case.")
        return 2
    live = json.loads((case_dir / "case.json").read_text())
    get, pages = _replay_network(case_dir)
    tape = get.tape
    if not tape.present:
        print(f"FAIL: {case_dir} has no replay tape (raw/tape/). It was made before tapes were recorded, or by a "
              f"command that does not record one. Run the live command again with this version.")
        return 2
    if int(live.get("pre_run_leads") or 0) > 1:
        print(f"WARNING: the live case already had {live['pre_run_leads']} leads before its last run: parity "
              f"covers a fresh case only. Use a new --slug for a parity check.")
    out = base / f"{case_dir.name}-replay"
    if out.exists():
        aside = out.with_name(f"{out.name}.bak-{datetime.now().strftime('%Y%m%d-%H%M')}")
        shutil.move(str(out), str(aside))
        print(f"moved the previous replay aside: {aside}")
    import crimerecord
    from expand import expand
    from llm import LLM, ReplayLLM
    from net import Fetcher
    print(f"replaying {case_dir} -> {out}: {sum(len(q) for q in tape.queues.values())} recorded answer(s) for "
          f"{len(tape.queues)} URL(s)")
    old_run_date = identity.RUN_DATE
    with mock.patch.object(config, "CASES_DIR", base):
        c = make_replay_case(live, case_dir, base)
        f = Fetcher(c)
        f._raw_get = get
        f.robots_allows = lambda u: True
        f.sleep = lambda s: None
        f.before_request = tape.refusal
        f.cooling = lambda host: False
        f.use_trafilatura = live.get("extractor") == "trafilatura"
        llm_tape = case_dir / "raw" / "tape" / "llm.jsonl"
        llm = ReplayLLM(c, llm_tape) if llm_tape.exists() else LLM(enabled=False)
        try:
            if live.get("record_budget") is not None and c.profile == "crime":
                crimerecord.run(c, f, llm, budget=int(live["record_budget"]))
            params = live.get("expand_params")
            if params:
                expand(c, llm, fetcher=f, **params)
        finally:
            identity.RUN_DATE = old_run_date
        rows = _live_leads(case_dir)
        restored = restore_decisions(c, rows, case_dir)
        align_ids(c, rows)
        c.save()
        import report
        report.write(c)
        if c.profile == "crime":
            crimerecord.write_sheet(c)
    if isinstance(llm, ReplayLLM):
        print(f"Qwen answers replayed: {llm.hits}; prompts not on the tape: {llm.misses}")
    print(f"tape answers used: {tape.used}; requests the live run never made: {len(tape.misses)}"
          + (f" (e.g. {tape.misses[0]})" if tape.misses else ""))
    print(f"restored from the live case: {restored} rejection/namesake decision(s) whose source cannot be replayed")
    a, b = lead_rows(rows), lead_rows(_live_leads(out))  # both as saved (leads.csv), redacted the same way
    diff = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
    ca, cb = counts(r.get("status") for r in rows), counts(v[0] for v in b.values())
    print("counts (live vs replay): " + "; ".join(f"{k} {ca[k]} vs {cb[k]}" for k in ca)
          + f"; leads {len(a)} vs {len(b)}")
    if diff:
        print(f"replay parity: DIFFERENT ({len(diff)} lead(s))")
        for k in diff[:10]:
            print(f"  {k}: live {a.get(k, ('absent',))[:3]} | replay {b.get(k, ('absent',))[:3]}")
        return 1
    print("replay parity: IDENTICAL (every lead: id, status, type, source, summary)")
    return 0


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(2)
    sys.exit(replay(args[0]))
