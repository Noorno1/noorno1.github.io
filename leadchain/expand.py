"""Module 5 — expand open leads into child leads, up to a depth cap and a budget.

Each run is a job in cases/<slug>/jobs/<timestamp>-expand.json. A job is
marked "finished" only when every step succeeded. On any error, including
LLM 503 "Loading" that lasts longer than 10 minutes, the job is marked
"failed" with the error, and the exception propagates (non-zero exit).
"""
from __future__ import annotations

import sys

import json
import time
import traceback

import config
import footprint
import media
import records
from guardrails import GuardrailError, check_footprint_allowed
from ingest import corroborate_all, ingest_url
from net import Fetcher
from store import now_iso, safe_write

TIER_ORDER = {"T1": 0, "T2": 1, "T3": 2, "T4": 3}


class Job:
    def __init__(self, case, kind: str, params: dict):
        self.case = case
        self.path = case.dir / "jobs" / f"{now_iso().replace(':', '')}-{kind}.json"
        self.data = {"kind": kind, "status": "running", "started_at": now_iso(), "params": params,
                     "steps": []}
        self._write()

    def _write(self):
        safe_write(self.path, json.dumps(self.data, indent=2))

    def step(self, name: str, result):
        self.data["steps"].append({"at": now_iso(), "step": name, "result": result})
        self._write()

    def finish(self):
        self.data.update(status="finished", finished_at=now_iso())
        self._write()

    def fail(self, err: BaseException):
        self.data.update(status="failed", failed_at=now_iso(), error=f"{type(err).__name__}: {err}",
                         traceback=traceback.format_exc()[-2000:])
        self._write()


def run_job(case, kind: str, params: dict, fn):
    job = Job(case, kind, params)
    case.autosave = True  # leads.csv / evidence.csv written after every new lead, not only at the end
    try:
        result = fn(job)
    except BaseException as e:  # noqa: BLE001 — record, then re-raise loudly
        try:
            case.save()
        finally:
            job.fail(e)
        raise
    case.save()
    job.finish()
    return result


def expand(case, llm, depth_cap: int | None = None, budget: int | None = None, offline: bool = False,
           seed_modules: bool = True, usernames: bool = True, wmn_sites: int = 0, maigret_top: int = 300,
           tape: bool = False, fetcher=None, time_limit: float | None = None):
    """tape: record every answer (redacted) and Qwen's answers for tools/bench_replay.py. fetcher: a prepared
    Fetcher (the replay's tape-backed one)."""
    depth_cap = config.DEFAULT_DEPTH_CAP if depth_cap is None else depth_cap
    budget = config.DEFAULT_BUDGET if budget is None else budget
    params = {"depth_cap": depth_cap, "budget": budget, "llm": llm.enabled, "usernames": usernames}

    def body(job: Job):
        llm.health()  # fail loudly before any work if the local LLM is unusable
        import timing
        replaying = bool(case.meta.get("replay_of"))
        clock = timing.Clock(case, "expand", limit=time_limit or (config.PROSPECT_TIME_LIMIT
                             if case.profile == "sales-prospect" else None))
        f = fetcher or Fetcher(case, offline=offline)
        if tape and not replaying:  # U6: a replay can repeat this run exactly
            from datetime import date
            case.meta["run_date"] = date.today().isoformat()
            case.meta["pre_run_leads"] = len(case.leads)
            case.meta["expand_params"] = {"depth_cap": depth_cap, "budget": budget, "usernames": usernames,
                                          "wmn_sites": wmn_sites, "maigret_top": maigret_top,
                                          "seed_modules": seed_modules}
            f.start_tape()
            if getattr(llm, "enabled", False) and hasattr(llm, "start_tape"):
                llm.start_tape(case)
        root = case.leads[min(case.leads)]
        subject = case.subject["name"]
        try:
            check_footprint_allowed(case.meta, subject)
            fp_ok = True
        except GuardrailError as e:
            fp_ok = False
            job.step("footprint", f"refused: {e}")
        if seed_modules and root.status == "open" and not case.children(root.lead_id):
            root.status = "expanding"
            if fp_ok:
                job.step("footprint", footprint.run(case, f, llm, subject, root.lead_id, usernames=usernames,
                                                    wmn_sites=wmn_sites, maigret_top=maigret_top))
                case.save()
                clock.mark("footprint")
            job.step("records", records.run(case, f, llm, subject, root.lead_id))
            clock.mark("records")
            job.step("media", media.run(case, f, llm, parent_id=root.lead_id))
            clock.mark("media")
            case.save()
        processed = 0
        started = time.monotonic()
        cut = (case.meta.get("time_cut") or {}).get("expand_processed") if replaying else None
        while processed < budget:
            if cut is not None and processed >= cut:
                break  # the live run stopped here for time: the replay stops at the same lead
            if cut is None and not replaying and clock.past(0.7):  # U8: most of the time limit used
                case.meta.setdefault("time_cut", {})["expand_processed"] = processed
                print(f"[time] expand: {round(clock.elapsed())}s used of {clock.limit}s: no more pages are "
                      f"fetched (recorded in case.json time_cut)", file=sys.stderr)
                break
            queue = [l for l in case.leads.values()
                     if l.status == "open" and l.depth < depth_cap and l.type in ("mention", "document")
                     and l.source_url.startswith("http") and not case.evidence_for(l.lead_id)
                     and "records:links" not in l.found_by and l.found_by != "image_provenance"
                     and (fp_ok or l.source_tier in ("T1", "T2"))]
            if not queue:
                break
            queue.sort(key=lambda l: (TIER_ORDER.get(l.source_tier, 9), l.depth, -float(l.confidence)))
            lead = queue[0]
            lead.status = "expanding"
            st = ingest_url(case, f, llm, lead.source_url, lead.lead_id, f"expand:{lead.found_by}",
                            max_claims=6, lead_type=lead.type, into=lead)
            if lead.status == "expanding":
                lead.status = "open"
            processed += 1
            if processed % 5 == 0:
                case.save()
        clock.mark("pages")
        if fp_ok:
            job.step("signals", footprint.confirm_accounts(case, f))
        job.step("corroborate", corroborate_all(case))
        case.recompute_statuses()
        import discover
        job.step("corroborate_cited", discover.corroborate_cited(case))
        if root.status == "expanding":
            root.status = "open"
        case.recompute_statuses()
        clock.mark("corroboration")
        clock.finish()
        if f.count == 0 and f.errors > 0:
            raise RuntimeError(f"no public source was reachable ({f.errors} network errors, see "
                               f"raw/requests.log); job NOT finished")
        result = {"processed": processed, "requests": f.count, "source_errors": f.errors, "leads": len(case.leads),
                  "verified": sum(1 for l in case.leads.values() if l.status == "verified"),
                  "llm_calls": llm.calls, "seconds": round(time.monotonic() - started)}
        job.step("summary", result)
        return result

    return run_job(case, "expand", params, body)
