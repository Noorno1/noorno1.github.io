"""LeadChain v2: one bounded run per case (`./lc run`). See DESIGN.md.

    plan -> DISCOVER (parallel, hard cap 25% of the budget) -> rank -> READ (parallel per-host lanes, the best
    candidates first) -> ANALYSE (serial, in rank order: noise gate, identity, facts, events) -> SECOND HOP (custody,
    court documents, corroboration) -> role -> evidence -> dark web (if on) -> outputs -> re-redact -> final scan

R1  the budget is split by phase; discovery can never eat the read phase; refusing hosts are skipped at once;
    every page is cached (the redacted tape) so a rerun is fast.
R5  discovery producers are pure, candidates are sorted (-score, url), analysis is serial in that order, the run
    date is frozen, Qwen answers are cached by prompt hash, every fetch is taped and the live run parses the taped
    (redacted) bytes, exactly as the replay does. Live and replay give the same verified set.
R7  a page must name the subject by first AND last name and state one strong anchor, or it is dropped (counted in
    the manifest). Namesakes are sealed: kept only as a URL hash and a reason, never listed.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import config
import identity
import seeds
from names import NameModel
from net import FetchRefused, Fetcher
from store import Case, now_iso, safe_append, safe_write
from tiers import is_aggregator, tier_of

# cumulative share of the budget at which each phase must end
PHASE_END = {"discovery": 0.25, "read": 0.55, "analyse": 0.80, "second_hop": 0.90}
READ_WORKERS = 8
MAX_READ = 80            # pages read per run (the best-ranked)


class Budget:
    def __init__(self, seconds: float, replay: bool = False):
        self.t0 = time.monotonic()
        self.total = float(seconds)
        self.replay = replay
        self.marks: list[tuple[str, float]] = []
        self._last = self.t0

    def at(self, phase: str) -> float | None:
        """The monotonic deadline of a phase; None in a replay (the replay is cut where the live run was, by the
        recorded refusals and the recorded read list, never by its own clock)."""
        return None if self.replay else self.t0 + self.total * PHASE_END[phase]

    def elapsed(self) -> float:
        return time.monotonic() - self.t0

    def mark(self, name: str) -> float:
        now = time.monotonic()
        d = now - self._last
        self._last = now
        self.marks.append((name, round(d, 1)))
        print(f"[time] {name}: {d:.1f}s (total {now - self.t0:.0f}s of {self.total:.0f}s)", file=sys.stderr)
        return d


# ---------------------------------------------------------------- R5: Qwen answers cached by prompt hash
def cache_llm(case, llm, offline: bool = False):
    """Every Qwen answer is kept in raw/tape/llm-cache.jsonl, keyed by the hash of the redacted prompt. A rerun and
    a replay get the SAME answer for the same prompt (a repeated prompt too), so the verified set cannot drift.
    offline=True (replay): no network call at all; a prompt not in the cache gets the heuristic answer."""
    import llm as llm_mod
    path = case.raw_dir / "tape" / "llm-cache.jsonl"
    cache: dict[str, str] = {}
    src = Path(case.meta.get("replay_of") or "") / "raw" / "tape" / "llm-cache.jsonl" if case.meta.get("replay_of") \
        else path
    for p in {src, path}:
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    e = json.loads(line)
                    cache.setdefault(e["key"], e["answer"])
                except (ValueError, KeyError):
                    continue
    orig = llm.chat

    def chat(system, user, max_tokens=None):
        k = llm_mod.tape_key(case, system, user)
        if k in cache:
            return cache[k]
        if offline:
            raise llm_mod.LLMUnavailable("not in the Qwen answer cache (replay)")
        ans = orig(system, user, max_tokens)
        cache[k] = ans
        safe_append(path, json.dumps({"key": k, "answer": case.clean(ans)}, sort_keys=True))
        return ans
    llm.chat = chat
    llm.cache_size = lambda: len(cache)
    if offline:  # a prompt the live run never asked (the code changed): the heuristic answer, never a crash
        judge, summarise = llm.judge, llm.summarise

        def judge_or_heuristic(subject, context, passage):
            try:
                return judge(subject, context, passage)
            except llm_mod.LLMUnavailable:
                return llm_mod.heuristic_relevance(subject, passage)

        def summarise_or_heuristic(text, max_words=40):
            try:
                return summarise(text, max_words)
            except llm_mod.LLMUnavailable:
                return llm_mod.heuristic_summary(text, max_words)
        llm.judge, llm.summarise = judge_or_heuristic, summarise_or_heuristic
    return llm


# ---------------------------------------------------------------- R7: the noise gate
def make_gate(case, model: NameModel, counts: dict, deferred: dict, url: str):
    """A function(response) -> drop reason or ''. First AND last name, plus one strong anchor; a page with the
    name but no anchor yet is deferred (the anchors grow as facts are learned) and checked again at the end."""
    def gate(r) -> str:
        text = (r.raw or {}).get("main") or (r.raw or {}).get("text", "") or r.text or ""
        head = f"{r.title or ''}\n{text}"
        if not model.names_in_full(head):
            why = "surname only" if model.surname_spans(head) else "subject not named"
            counts[why] = counts.get(why, 0) + 1
            return why
        ids = identity.subject_identifiers(case)
        if not identity._positive_anchors(ids, head):
            deferred[url] = r
            return "no anchor yet"
        return ""
    return gate


def drop_noise(case, model: NameModel, first_new: str, counts: dict) -> int:
    """R7 for the items older modules add straight to the case (search titles, references, GDELT hits): an item
    that was never read, whose title names the subject in full but states no strong anchor, is noise. It is taken
    out of the case (the count is kept in the manifest). An item without the name (a bare reference of an identity-
    matched article, a 'check by hand' locator) is not a claim about a person and stays."""
    ids = identity.subject_identifiers(case)
    gone = 0
    for l in sorted(list(case.leads.values()), key=lambda l: l.lead_id):
        if l.lead_id < first_new or l.type not in ("document", "mention") or l.status == "verified":
            continue
        if l.found_by in ("record", "new-case") or l.found_by.startswith(("records:links", "robin")):
            continue
        if case.children(l.lead_id) or any(e.raw_file for e in case.evidence_for(l.lead_id)):
            continue
        if l.status not in ("dead", "namesake?", "open"):
            continue
        if not model.names_in_full(l.summary) or identity._positive_anchors(ids, l.summary):
            continue
        del case.leads[l.lead_id]
        case.evidence = [e for e in case.evidence if e.lead_id != l.lead_id]
        counts["named but unread, no anchor"] = counts.get("named but unread, no anchor", 0) + 1
        gone += 1
    if gone:
        case._dirty = True
    return gone


# ---------------------------------------------------------------- the run's plan (replay record, not a listing)
def _plan_path(case) -> Path:
    return case.raw_dir / "tape" / "v2-plan.json"


def plan_get(case, key: str, default=None):
    p = _plan_path(case)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8")).get(key, default)


def plan_set(case, key: str, value) -> None:
    """The ranked candidates, the pages analysed (in order) and any time cut: what a replay needs to read the same
    pages in the same order. Kept with the tape in raw/tape/, not in case.json (it lists namesake addresses too)."""
    p = _plan_path(case)
    p.parent.mkdir(parents=True, exist_ok=True)
    d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    d[key] = value
    safe_write(p, json.dumps(d, indent=1, sort_keys=True))


# ---------------------------------------------------------------- phases
def discover(case, f: Fetcher, model, budget: Budget, report: dict) -> list:
    """All producers in parallel, each with its own deadline (the discovery cap). Pure: no lead is made here."""
    ids = identity.subject_identifiers(case)
    dl = budget.at("discovery")
    results: dict[str, list] = {}

    def run(name, fn):
        f.thread_deadline(dl)
        f._tl.tally = tally = {"answered": 0, "failed": 0}
        t0 = time.monotonic()
        try:
            out = fn(case, f, model, ids)
            st = "ok" if out or tally["answered"] or not tally["failed"] else \
                f"no answer ({tally['failed']} request(s) refused or failed; see raw/requests.log)"
            report[name] = {"candidates": len(out), "seconds": round(time.monotonic() - t0, 1), "status": st,
                            "answered": tally["answered"], "failed": tally["failed"]}
            return out
        except FetchRefused as e:
            report[name] = {"candidates": 0, "status": f"cut: {e}"}
        except Exception as e:  # one source failing never stops the run
            report[name] = {"candidates": 0, "status": f"error: {type(e).__name__}: {str(e)[:120]}"}
        return []

    names = [n for n in seeds.PRODUCERS if n != "primary_documents" or ids.get("case_numbers")]
    with ThreadPoolExecutor(max_workers=len(names)) as ex:
        futs = {n: ex.submit(run, n, seeds.PRODUCERS[n]) for n in names}
        for n in names:  # collected in a fixed order (R5)
            results[n] = futs[n].result()
    cands = [c for n in names for c in results[n]]
    return seeds.rank(cands, model, ids)


def read(f: Fetcher, ranked: list, budget: Budget, limit: int = MAX_READ) -> list[str]:
    """Fetch the best candidates in parallel: one lane per host (per-host spacing and robots.txt hold; a host that
    refuses is dropped at once and never stalls the other lanes). Returns the URLs attempted, in rank order."""
    pick = [c for c in ranked if c.kind != "aggregator" and tier_of(c.url) != "T4"][:limit]
    if budget.replay:
        return [c.url for c in pick]
    lanes: dict[str, list[str]] = {}
    for c in pick:
        lanes.setdefault(urllib.parse.urlparse(c.url).hostname or "", []).append(c.url)
    dl = budget.at("read")

    def lane(item):
        host, urls = item
        f.thread_deadline(dl)
        for u in urls:
            if f.cooling(host) or (dl is not None and time.monotonic() > dl):
                break
            f.prefetch(u, purpose="read")
    with ThreadPoolExecutor(max_workers=READ_WORKERS) as ex:
        list(ex.map(lane, sorted(lanes.items())))
    return [c.url for c in pick if c.url in f.memo]


def analyse(case, f, llm, ranked: list, read_urls: list[str], rec_id: str, model, budget: Budget,
            counts: dict, deferred: dict, key: str = "analysed") -> dict:
    """Serial, in rank order: the same input always gives the same leads (R5)."""
    import crimerecord
    from ingest import ingest_url
    stats = {"analysed": [], "wikipedia": 0, "pages": 0}
    by_url = {c.url: c for c in ranked}
    dl = budget.at("analyse")
    f.deadline = dl
    order = plan_get(case, key) if budget.replay else read_urls
    wiki_doc = {}
    for url in order or []:
        if dl is not None and time.monotonic() > dl:
            plan_set(case, "analysis_cut", {"after": len(stats["analysed"]),
                                            "left": len(order) - len(stats["analysed"])})
            break
        c = by_url.get(url) or seeds.Candidate(url, kind="other")
        stats["analysed"].append(url)
        tier = tier_of(url)
        ids = identity.subject_identifiers(case)
        if c.kind == "wikipedia":
            st = ingest_url(case, f, llm, url, rec_id, "record:wikipedia", max_claims=12, title_hint=c.title)
            doc = st.get("doc")
            if doc is None or doc.status == "dead":
                continue
            raw_path = next((case.dir / e.raw_file for e in case.evidence_for(doc.lead_id) if e.raw_file), None)
            text = raw_path.read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1] \
                if raw_path and raw_path.exists() else ""
            if model.names_in_full(text):
                crimerecord._page_events(case, f, ids, url, doc, tier, text, raw_path, "matched")
                crimerecord.learn_facts(case, doc, text, raw_path)
            wiki_doc[url] = doc.lead_id
            stats["wikipedia"] += 1
            continue
        parent = wiki_doc.get(c.meta.get("cited_by", ""), rec_id)
        via = "record:wikipedia-ref" if c.kind == "wiki_ref" else f"record:{c.via or 'search'}"
        gate = make_gate(case, model, counts, deferred, url)
        st = ingest_url(case, f, llm, url, parent, via, max_claims=8, title_hint=c.title, gate=gate,
                        archived=c.meta.get("archived", ""), live_ok=c.meta.get("live", True))
        if st.get("dropped"):
            continue
        stats["pages"] += 1
        crimerecord._judge_page(case, f, ids, url, tier, st)
    plan_set(case, key, stats["analysed"])
    return stats


def recheck_deferred(case, f, llm, rec_id: str, model, counts: dict, deferred: dict) -> int:
    """Pages that named the subject in full but had no anchor when read: checked again with the facts learned
    since (in their original order). Still no anchor: dropped and counted."""
    import crimerecord
    from ingest import ingest_url
    n = 0
    for url in list(deferred):
        r = deferred.pop(url)
        ids = identity.subject_identifiers(case)
        text = (r.raw or {}).get("main") or (r.raw or {}).get("text", "") or ""
        if not identity._positive_anchors(ids, f"{r.title}\n{text}"):
            counts["no anchor"] = counts.get("no anchor", 0) + 1
            continue
        st = ingest_url(case, f, llm, url, rec_id, "record:deferred", max_claims=8, prefetched=(r, "live"))
        crimerecord._judge_page(case, f, ids, url, tier_of(url), st)
        n += 1
    return n


# ---------------------------------------------------------------- the crime run
def run_crime(case, f, llm, budget: Budget, cli_role: str = "") -> dict:
    import crimerecord
    import role as role_mod
    rep = {"phases": {}, "discovery": {}, "dropped": {}, "skipped": {}}
    case.meta.setdefault("run_date", date.today().isoformat())
    identity.RUN_DATE = date.fromisoformat(case.meta["run_date"])
    ids = identity.subject_identifiers(case)
    if ids["born"] and identity.age_on(ids["born"], identity.today()) < 18:
        from guardrails import GuardrailError
        raise GuardrailError("the subject is a minor: record lookups are refused")
    model = NameModel.from_case(case)
    rec = case.find(summary=f"Criminal-record search for {case.subject['name']}") or \
        case.add_lead("document", f"Criminal-record search for {case.subject['name']}", [min(case.leads)],
                      found_by="record", confidence=0.9)
    f.fast_fail = True
    f.parse_recorded = True
    first_new = case.next_id()  # leads made from here on are this run's (the R7 noise pass looks at these)
    ranked = discover(case, f, model, budget, rep["discovery"])
    rep["candidates"] = len(ranked)
    for name, r in sorted(rep["discovery"].items()):
        if r.get("status") != "ok":
            rep["skipped"][f"discovery:{name}"] = r["status"]
    rep["phases"]["discovery"] = budget.mark("discovery (parallel, capped)")
    plan_set(case, "ranked", [{"url": c.url, "kind": c.kind, "score": c.score} for c in ranked[:200]])
    read_urls = read(f, ranked, budget)
    rep["read"] = len(read_urls)
    rep["phases"]["read"] = budget.mark(f"read ({len(read_urls)} pages, parallel lanes)")
    counts, deferred = rep["dropped"], {}
    st = analyse(case, f, llm, ranked, read_urls, rec.lead_id, model, budget, counts, deferred)
    rep["analysed"] = len(st["analysed"])
    # aggregator hits are never fetched: T4 mentions, always needs-public-confirm
    for c in ranked:
        if c.kind == "aggregator" and model.names_in_full(c.title):
            case.add_lead("mention", f"Mugshot aggregator listing: {c.title}", [rec.lead_id], source_url=c.url,
                          found_by="record:aggregator", confidence=0.2,
                          notes="T4: unconfirmed copy of a booking record. Confirm with the booking agency or court.")
        elif c.kind == "aggregator":
            counts["aggregator without full name"] = counts.get("aggregator without full name", 0) + 1
    rep["phases"]["analyse"] = budget.mark("analyse (serial, rank order)")
    # second pass over court documents once a case number is known (it was not at the start)
    if not ids.get("case_numbers") and identity.subject_identifiers(case).get("case_numbers"):
        f.deadline = budget.at("second_hop")
        more = seeds.primary_documents(case, f, model, identity.subject_identifiers(case))
        more = [c for c in seeds.rank(more, model, identity.subject_identifiers(case)) if c.url not in read_urls]
        if more:
            for c in more[:12]:
                if not budget.replay:
                    f.prefetch(c.url, purpose="court document")
            analyse(case, f, llm, more, [c.url for c in more][:12], rec.lead_id, model, budget, counts, deferred,
                    key="analysed_documents")
    f.deadline = budget.at("second_hop")
    stats = {}
    crimerecord.second_hop(case, f, llm, rec.lead_id, stats)
    rep["deferred_recovered"] = recheck_deferred(case, f, llm, rec.lead_id, model, counts, deferred)
    from ingest import corroborate_all
    corroborate_all(case)
    case.recompute_statuses()
    drop_noise(case, model, first_new, counts)
    rep["phases"]["second_hop"] = budget.mark("second hop (custody, court documents, corroboration)")
    # namesakes: sealed by the store (details withheld, ids hashed); never listed in any output
    case.save()
    rep["sealed_namesakes"] = sum(1 for l in case.leads.values() if l.status == "not-subject")
    rep["role"] = role_mod.apply(case, cli_role)
    f.deadline = None
    rep["custody_docket"] = {k: stats.get(k) for k in ("bop", "custody", "docket") if k in stats}
    return rep  # record.md is written with the other outputs (after namesakes are sealed)


def run_prospect(case, f, llm, budget: Budget) -> dict:
    """Sales prospect / client research: the expand job inside the same budget (R1), plus the website's tech stack."""
    import expand
    import techstack
    rep = {"phases": {}, "skipped": {}, "dropped": {}}
    f.fast_fail = True
    f.parse_recorded = True
    f.deadline = budget.at("second_hop")
    depth, b = (3, 60) if case.profile == "client-research" else (2, 40)
    left = None if budget.replay else max(30, int(budget.at("second_hop") - time.monotonic()))
    try:
        rep["expand"] = expand.expand(case, llm, depth_cap=depth, budget=b, fetcher=f, time_limit=left,
                                      usernames=False)  # R5: no untaped subprocess scanners (maigret/sherlock)
    except RuntimeError as e:  # e.g. no public source reachable: reported, the run carries on to its outputs
        rep["expand"] = {"status": "failed", "reason": str(e)}
        rep["skipped"]["expand"] = str(e)
    rep["phases"]["expand"] = budget.mark("expand (company, people, web)")
    rep["techstack"] = techstack.detect(case, f)
    if rep["techstack"].get("status") != "done":
        rep["skipped"]["techstack"] = rep["techstack"].get("reason", "")
    rep["phases"]["techstack"] = budget.mark("website tech stack")
    f.deadline = None
    return rep


# ---------------------------------------------------------------- R1: the page cache (the case's own tapes)
def install_page_cache(case, f: Fetcher, max_age_days: int = 30) -> int:
    """A rerun answers from the redacted pages earlier runs taped (raw/tape/index*.jsonl), so it is fast and reads
    the same bytes. Only successful answers younger than max_age_days are used. Returns the number of cached URLs."""
    import gzip
    from datetime import datetime, timedelta
    d = case.raw_dir / "tape"
    cache: dict[str, tuple] = {}
    if not d.is_dir():
        return 0
    cutoff = datetime.now() - timedelta(days=max_age_days)
    for idx in sorted(d.glob("index*.jsonl")):
        if datetime.fromtimestamp(idx.stat().st_mtime) < cutoff:
            continue
        for line in idx.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("body") and int(e.get("status") or 0) < 400 and e["url"] not in cache:
                cache[e["url"]] = (int(e["status"]), e.get("ctype", ""), d / e["body"], e.get("final") or e["url"])
    raw_get = f._raw_get

    def cached(url, headers=None, timeout=None):
        hit = cache.get(url)
        if hit is not None and hit[2].exists():
            return hit[0], hit[1], gzip.decompress(hit[2].read_bytes()), hit[3]
        return raw_get(url, headers=headers, timeout=timeout)
    f._raw_get = cached
    f.cached_urls = len(cache)
    return len(cache)


# ---------------------------------------------------------------- the whole run
def run(case, llm, minutes: float = 18.0, cli_role: str = "", refresh: bool = False, replay_fetcher=None) -> dict:
    """One bounded run of a case. Returns the manifest (also written to manifest.json). Exit code in
    manifest['exit_code']: 0 ok, 2 low coverage (< 50% of the critical facts), 3 leak or rule violation."""
    import outputs
    replay = replay_fetcher is not None
    budget = Budget(minutes * 60, replay=replay)
    case.meta["layout"] = "v2"  # evidence.csv becomes the brief's evidence list; the page ledger moves to raw/
    case.evidence_path = case.raw_dir / "evidence-ledger.csv"
    if replay:
        f = replay_fetcher
    else:
        f = Fetcher(case)
        if not refresh:
            install_page_cache(case, f)
        f.start_tape()
    case.autosave = True
    llm = cache_llm(case, llm, offline=replay)
    if not replay:  # what a replay needs to start from the same place
        from datetime import date as _date
        case.meta["run_date"] = _date.today().isoformat()  # frozen for this run; the replay reuses it (R5)
        case.meta.update(v2_minutes=minutes, v2_cli_role=cli_role, v2_llm=bool(getattr(llm, "enabled", False)))
        case.subject.setdefault("role_at_start", case.subject.get("role", "unknown"))
        case.subject.setdefault("case_numbers_at_start", list(case.subject.get("case_numbers", [])))
    manifest = {"slug": case.slug, "profile": case.profile, "started": now_iso(), "run_date": case.meta.get("run_date"),
                "budget_seconds": budget.total, "mode": "replay" if replay else "live",
                "llm": "qwen" if getattr(llm, "enabled", False) else "off (--no-llm)", "skipped": {}}
    if case.profile == "crime":
        rep = run_crime(case, f, llm, budget, cli_role)
    else:
        rep = run_prospect(case, f, llm, budget)
    manifest.update(rep)
    manifest["skipped"].update(rep.get("skipped", {}))
    # primary evidence (court filings, agency releases, official video): needs a charged/convicted subject
    if case.profile == "crime":
        manifest["evidence"] = outputs.evidence_step(case, f, llm, budget, manifest["skipped"])
        manifest["phases"]["evidence"] = budget.mark("evidence catalog")
    # dark web: only through the isolated container, only when switched on and healthy (R6)
    manifest["darkweb"] = outputs.darkweb_step(case, manifest["skipped"])
    manifest["fetch"] = {"requests": f.count, "errors": f.errors, "prefetched_used": f.memo_hits,
                         "cached_urls": getattr(f, "cached_urls", 0),
                         "unavailable_hosts": sorted((case.meta.get("unavailable_sources") or {}).keys())}
    case.save()
    manifest.update(outputs.write_all(case, llm, manifest))
    manifest["phases"]["outputs"] = budget.mark("outputs")
    manifest["seconds"] = round(budget.elapsed(), 1)
    manifest["finished"] = now_iso()
    return outputs.finish(case, manifest)


def replay(slug: str, base: Path | None = None) -> tuple[dict, dict]:
    """Replay a live v2 run into cases/<slug>-replay/ from its tapes only (no network, no Qwen), and compare the
    verified sets. Returns (replay manifest, parity {'identical': bool, 'only_live': [...], 'only_replay': [...]})."""
    import shutil
    import llm as llm_mod
    sys.path.insert(0, str(config.ROOT / "tools"))
    from check_watts import Tape
    base = Path(base or config.CASES_DIR)
    live = Case(slug, base)
    dest = base / f"{slug}-replay"
    if dest.exists():
        from datetime import datetime
        dest.rename(base / f"{slug}-replay.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    s = live.meta["subject"]
    c = Case.create(s["name"], live.profile, case_name=live.meta.get("case_name", ""), aliases=s.get("aliases", []),
                    dob=s.get("dob", ""), age_range=s.get("age_range", ""), location=s.get("location", ""),
                    role=live.meta.get("v2_cli_role") or s.get("role_at_start") or "unknown", base=base,
                    slug=f"{slug}-replay", country=s.get("country", ""), case_numbers=s.get("case_numbers_at_start",
                    s.get("case_numbers", [])), company=live.meta.get("business", {}).get("name", ""),
                    domain=live.meta.get("business", {}).get("domain", ""))
    for k in ("protected", "redact_hashes", "people", "run_date", "time_cut"):
        if k in live.meta:
            c.meta[k] = json.loads(json.dumps(live.meta[k]))
    c.meta["layout"] = "v2"
    c.meta["replay_of"] = str(live.dir)
    shutil.copytree(live.raw_dir / "tape", c.raw_dir / "tape", dirs_exist_ok=True)
    c.save()
    tape = Tape(live.dir)
    f = Fetcher(c)
    f.before_request = tape.refusal

    def answer(url, headers=None, timeout=None):
        hit = tape.answer(url)
        if hit is None:
            raise ConnectionError("not on the live run's tape")
        return hit
    f._raw_get = answer
    model = llm_mod.LLM(enabled=bool(live.meta.get("v2_llm")))
    man = run(c, model, minutes=float(live.meta.get("v2_minutes", 18)), cli_role=live.meta.get("v2_cli_role", ""),
              replay_fetcher=f)
    parity = compare(live, Case(f"{slug}-replay", base))
    return man, parity


def verified_set(case) -> set[tuple]:
    """What a run verified, independent of lead numbering: (kind, value, source) for every verified fact and
    event, sorted."""
    import crimerecord
    out = set()
    for r in crimerecord.case_fact_rows(case) if case.profile == "crime" else []:
        if r["verified"]:
            out.add(("fact", r["key"], identity.fact_sig(r["key"], r["value"])))
    for l in case.leads.values():
        if l.status == "verified":
            out.add(("lead", l.type, seeds.canonical(l.source_url), " ".join(l.summary.split())[:200]))
    return out


def compare(live, rep) -> dict:
    a, b = verified_set(live), verified_set(rep)
    return {"identical": a == b, "verified_live": len(a), "verified_replay": len(b),
            "only_live": sorted(map(str, a - b))[:20], "only_replay": sorted(map(str, b - a))[:20]}
