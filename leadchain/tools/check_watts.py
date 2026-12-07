#!/usr/bin/env python3
"""Acceptance check for the Watts record lookup, against an independently verified ANSWER KEY
(tests/fixtures/watts_answer_key.json). Run after `./lc lookup ... Christopher Watts ...`:

  .venv/bin/python tools/check_watts.py [case-slug] [--key path] [--structure-only]

FAIL on any of:
  * a wrong-person record among the verified leads (e.g. BOP register no. 77281-510), or a known namesake that is
    not labelled "namesake – not the subject";
  * a wrong label: a fact event the answer key rules out (Watts was never "wanted"), a date that disagrees with the
    key, a conviction/sentence taken from a page published before the guilty plea, a related-stories headline;
  * a missing key fact (arrest, firing, plea, sentence and its terms, date of birth, judge, case number 2018CR2003,
    custody at Dodge Correctional Institution, Wisconsin) or a missing court-docket / state DOC step;
  * fewer than 95% of the verified leads correct, or any protected name left in an output (redaction scan).
--structure-only runs only the structural checks (sections present, counts agree, identity gate).
--replay CASE_DIR re-runs the current code over the pages a live case saved (raw/ and raw/html/, no network) and
checks the result: the offline simulation can pass while the live run fails, a replay of the live pages cannot.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import identity  # noqa: E402
from tiers import registered_domain  # noqa: E402
from store import Case, is_auto, ref_id  # noqa: E402

DEFAULT_KEY = ROOT / "tests" / "fixtures" / "watts_answer_key.json"
TARGET = 0.95


def _kv(notes: str) -> dict:
    return dict(x.split("=", 1) for x in (notes or "").split("; ") if "=" in x)


def _day(s: str):
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def _text(l) -> str:
    return f"{l.summary} {l.source_url} {l.notes}"


def _fact_text(l) -> str:
    """The lead's text plus its dates written as YYYY-MM-DD, so "Aug. 15" (year from the page's date) or "11/6/2018"
    matches the key's date forms (retest 5, F2)."""
    from extract import dated_spans
    t = _text(l)
    pub = _day(_kv(l.notes).get("published"))
    return t + " " + " ".join(d.date().isoformat() for _, d in dated_spans(l.summary, pub))


def structural(c) -> list[tuple[str, bool, str]]:
    ver = [l for l in c.leads.values() if l.status == "verified"]
    auto_ver = [l for l in ver if is_auto(l.found_by) and l.type in ("claim", "document", "mention", "media")]
    bad = [l for l in auto_ver if c.identity_of(l) != "matched" and "verified by agreement" not in l.notes]
    weld = [l for l in ver if re.search(r"(?i)weld", _text(l))]
    news18 = [l for l in ver if l.source_tier == "T2" and re.search(r"2018", _text(l))]
    wiki = [l for l in ver if "wikipedia.org/wiki/" in l.source_url]
    report = (c.dir / "report.md").read_text() if (c.dir / "report.md").exists() else ""
    sheet = (c.dir / "record.md").read_text() if (c.dir / "record.md").exists() else ""
    m = re.search(r"Verified: (\d+)", report)
    return [
        ("verified leads that are neither identity-matched nor verified by agreement", not bad,
         f"{len(bad)}: " + "; ".join(l.lead_id for l in bad[:8])),
        ("Weld County case material verified", bool(weld), f"{len(weld)} lead(s)"),
        ("2018 news (T2) verified", bool(news18), f"{len(news18)} lead(s)"),
        ("Wikipedia article verified", bool(wiki), ", ".join(l.source_url for l in wiki) or "none"),
        ("report lists 'Possible namesakes (not this person)'", "## Possible namesakes (not this person)" in report, ""),
        ("report lists 'Namesakes – not the subject (rejected)'", "## Namesakes – not the subject (rejected)" in report, ""),
        ("record sheet lists 'Possible namesakes (not this person)'", "## Possible namesakes (not this person)" in sheet, ""),
        ("record sheet lists 'Namesakes – not the subject (rejected)'", "## Namesakes – not the subject (rejected)" in sheet, ""),
        ("report verified count = leads.csv", bool(m) and int(m.group(1)) == len(ver),
         f"report {m.group(1) if m else '?'} vs {len(ver)}"),
    ]


def evaluate(c, key: dict, pdf_text: str | None = None) -> dict:
    """Score the case against the answer key. Returns a dict with wrong (lead id -> reasons), missing facts,
    namesakes, redaction result and the checks list."""
    import discover
    import protect
    c.recompute_statuses()
    ver = sorted((l for l in c.leads.values() if l.status == "verified"), key=lambda l: l.lead_id)
    cu = key["custody"]
    kid = identity.subject_identifiers(type("K", (), {"subject": {
        "name": key["subject"], "aliases": key["aliases"], "dob": key["dob"], "location": key["location"],
        "court": key["court"], "judge": key["judge"], "case_numbers": key["case_numbers"], "facility": cu["facility"],
        "custody": cu["type"], "custody_state": cu["state"], "sentence": "five life sentences without parole"},
        "meta": {}})())
    wrong: dict[str, list[str]] = {}

    def flag(l, why):
        wrong.setdefault(l.lead_id, []).append(why)
    plea = _day(key["guilty_plea_date"])
    for l in ver:
        t = _text(l)
        for mk in key["wrong_person_markers"]:
            if mk.lower() in t.lower():
                flag(l, f"wrong person ({mk})")
        if l.found_by == "record:bop":
            flag(l, "wrong person (federal BOP record; the subject is in state custody)")
        st, why = identity.assess(kid, l.summary)
        if st == "mismatch" and why[-1] != "full name not found":
            flag(l, f"wrong person ({why[-1]})")
        if re.search(r"(?i)\bread more\b|\brelated (?:stories|articles)\b", l.summary):
            flag(l, "navigation / related-stories text taken as a fact")
        cert_m = re.search(r"\bcertainty=(\w+)", l.notes or "")
        if cert_m and cert_m.group(1) != "fact":
            flag(l, f"verified with certainty={cert_m.group(1)} (only a stated fact can be verified)")
        if l.found_by != "record:event":
            continue
        kv = _kv(l.notes)
        ev, cert = kv.get("event"), kv.get("certainty", "fact")
        if cert != "fact":
            continue
        if ev != "sentence" and any(x.lower() in l.summary.lower() for x in key.get("sentence_terms", [])):
            flag(l, f"wrong label: '{ev}' for a sentence term (the key's sentence terms are a sentence)")
            continue
        if ev not in key["allowed_fact_events"]:
            flag(l, f"wrong label: '{ev}' (the answer key has no {ev} event)")
            continue
        when = _day(kv.get("when"))
        if when and "year only" not in kv.get("when", "") and ev in key["event_dates"] \
                and when.isoformat() not in key["event_dates"][ev]:
            flag(l, f"wrong label/date: {ev} on {when} (key: {', '.join(key['event_dates'][ev])})")
        pub = _day(kv.get("published"))
        if ev in ("conviction", "sentence") and pub and plea and pub < plea:
            flag(l, f"wrong label: {ev} from a page published {pub}, before the plea on {plea}")
    # namesakes from the key must be kept and labelled
    namesakes = []
    for ns in key["namesakes"]:
        if ns.get("match_domain"):  # a same-named person's page (retest 4, A2: Ontario namesakes)
            hits = [l for l in c.leads.values() if l.source_url.startswith("http")
                    and registered_domain(l.source_url) == ns["match_domain"]]
            for l in hits:
                namesakes.append((l, "not-subject" if l.status in ("namesake?", "not-subject") else l.status,
                                  identity.rejection_reason(l.notes) or identity.reason_of(l.notes)))
            if not hits:
                namesakes.append((None, "not returned in this run", ns["why"]))
            continue
        hits = [l for l in c.leads.values() if ns["match"] in _text(l) or ref_id(ns["match"]) in (l.notes or "")]
        for l in hits:
            namesakes.append((l, l.status, identity.rejection_reason(l.notes)))
        if not hits:
            namesakes.append((None, "not returned in this run", ns["why"]))
    unlabelled = [x for x in namesakes if x[0] is not None and x[1] != "not-subject"]
    # key facts present among verified leads
    facts = {}
    for kf in key["key_facts"]:
        found = [l for l in ver if all(a.lower() in _fact_text(l).lower() for a in kf["all"])
                 and (not kf["any"] or any(a.lower() in _fact_text(l).lower() for a in kf["any"]))]
        # an event lead whose structured fields carry the fact (event=plea, when=2018-11-06, certainty=fact)
        dates = key["event_dates"].get(kf["id"], [])
        for l in ver:
            kv = _kv(l.notes)
            if l.found_by == "record:event" and kv.get("event") == kf["id"] and kv.get("certainty", "fact") == "fact" \
                    and (kv.get("when") or "")[:10] in dates and "year only" not in kv.get("when", "") \
                    and l not in found:
                found.append(l)
        facts[kf["label"]] = found
    want = {identity.case_key(x) for x in key["case_numbers"]}
    facts["Case number " + key["case_numbers"][0]] = [
        l for l in ver if want & {identity.case_key(m.group(0)) for m in identity.CASE_NO_RE.finditer(_text(l))}]
    cu = key["custody"]
    facts[f"Custody: {cu['facility']}, {cu['town']}, {cu['state']}"] = [
        l for l in ver if cu["facility"].lower() in _text(l).lower()]
    missing = [k for k, v in facts.items() if not v]
    steps = c.meta.get("steps") or {}
    step_gaps = discover.completeness(c)
    doc_ok = cu["state"] in (steps.get("doc_lookup") or [])
    # redaction scan over every output (and the text drawn into the PDF)
    extra = {}
    if pdf_text is None:
        try:
            import dossier
            dossier.Dossier(c).write(Path(tempfile.mkdtemp()) / "check.pdf")
            pdf_text = "\n".join(dossier.LAST_TEXT)
        except ImportError:
            pdf_text = None
    if pdf_text:
        extra["dossier.pdf (text drawn into the PDF)"] = pdf_text
    red = protect.scan(c, extra)
    n = len(ver)
    correct = n - len(wrong)
    pct = correct / n if n else 0.0
    wrong_person = [k for k, v in wrong.items() if any(x.startswith("wrong person") for x in v)]
    checks = [
        ("no wrong-person record among verified leads", not wrong_person, ", ".join(wrong_person) or "none"),
        ("known namesakes kept and labelled 'namesake – not the subject'", not unlabelled,
         "; ".join(f"{l.lead_id} is {s}" for l, s, _ in unlabelled) or "ok"),
        ("no wrong event labels", not [k for k, v in wrong.items() if any("label" in x for x in v)],
         "; ".join(f"{k}: {v[0]}" for k, v in wrong.items() if any("label" in x for x in v)) or "none"),
        ("no verified lead marked certainty=possible (only stated facts are verified)",
         not [k for k, v in wrong.items() if any("certainty=" in x for x in v)],
         "; ".join(k for k, v in wrong.items() if any("certainty=" in x for x in v)) or "none"),
        ("no navigation / related-stories text verified",
         not [k for k, v in wrong.items() if any("navigation" in x for x in v)], ""),
        ("every key fact verified", not missing, "missing: " + "; ".join(missing) if missing else "all found"),
        ("court-docket and state DOC steps done (custody state searched)", not step_gaps and doc_ok,
         "; ".join(step_gaps) or ("ok" if doc_ok else f"DOC lookup did not cover {cu['state']}")),
        (f"at least {TARGET:.0%} of verified leads correct", pct >= TARGET, f"{correct}/{n} = {pct:.1%}"),
        ("redaction scan: no protected name in any output", not red["leaks"],
         "; ".join(f"{k}: {', '.join(v)} ({', '.join(repr(x) for x in red.get('strings', {}).get(k, []))})"
                   for k, v in red["leaks"].items()) or
         f"{len(red['checked'])} outputs, {red['names_on_list']} names on the redact list"),
    ]
    return {"verified": n, "correct": correct, "pct": pct, "wrong": wrong, "facts": facts, "missing": missing,
            "namesakes": namesakes, "redaction": red, "checks": checks}


def main(slug: str = "christopher-watts-record", key_path: str | Path | None = DEFAULT_KEY) -> int:
    try:
        c = Case(slug)
    except FileNotFoundError:
        print(f"FAIL: no case '{slug}' yet. Run the ./lc lookup command first; it creates the case.")
        return 2
    c.recompute_statuses()
    checks = structural(c)
    res = None
    if key_path:
        key = json.loads(Path(key_path).read_text())
        res = evaluate(c, key)
        checks += res["checks"]
    for label, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {label}  {detail}")
    ver = [l for l in c.leads.values() if l.status == "verified"]
    print(f"verified={len(ver)}, possible namesakes={sum(1 for l in c.leads.values() if l.status == 'namesake?')}, "
          f"rejected namesakes={sum(1 for l in c.leads.values() if l.status == 'not-subject')}")
    if res:
        print(f"answer key: {res['correct']} of {res['verified']} verified leads correct ({res['pct']:.1%})")
        for lid, why in res["wrong"].items():
            print(f"  WRONG {lid}: {'; '.join(why)}")
        for l, st, why in res["namesakes"]:
            print(f"  namesake {l.lead_id if l else '-'}: {st} — {why}")
    unavailable = c.meta.get("unavailable_sources") or {}
    if unavailable:
        print("sources unavailable during the run: " + ", ".join(unavailable))
    ok = all(x[1] for x in checks)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


def _replay_network(case_dir: Path):
    """A network that answers only with what a live run captured: the stored redacted HTML copy (raw/html/) or the
    stored text of each URL, the HTTP status logged for refused or missing pages, and a connection error for
    anything the live run never fetched."""
    import gzip
    pages: dict[str, tuple[str, bytes]] = {}
    for p in sorted((case_dir / "raw").glob("*.txt")):
        head, _, body = p.read_text(encoding="utf-8", errors="replace").partition("\n---\n")
        h = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
        if "URL" not in h:
            continue
        html = case_dir / "raw" / "html" / f"{h.get('SHA256_ORIGINAL', '')[:12]}.html.gz"
        ctype = h.get("CONTENT_TYPE", "")
        if html.exists():
            pages[h["URL"]] = ("text/html", gzip.decompress(html.read_bytes()))
        else:
            body = body.split("\n\n=== MAIN ARTICLE TEXT ===\n", 1)
            text = body[1] if len(body) > 1 and len(body[1]) > len(body[0]) else body[0]
            pages[h["URL"]] = (ctype if "json" in ctype or "xml" in ctype else "text/plain", text.encode("utf-8"))
    status: dict[str, int] = {}
    log = case_dir / "raw" / "requests.log"
    if log.exists():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            f = line.split("\t")
            if len(f) >= 6 and f[1] == "GET" and f[2].isdigit():
                status[f[5]] = int(f[2])

    # archive copies the live run used: the Wayback "available" API (never stored) is answered from them
    archived: dict[str, str] = {}
    for u in pages:
        m = re.match(r"https?://web\.archive\.org/web/(\d+)[a-z_]*/(https?://.+)$", u)
        if m:
            archived[m.group(2).rstrip("/")] = u

    tape = Tape(case_dir)

    def get(url, headers=None, timeout=None):
        hit = tape.answer(url)
        if hit is not None:
            return hit
        for u in (url, url.rstrip("/"), url + "/"):
            if u in pages:
                ctype, body = pages[u]
                return 200, ctype, body, url
        if "archive.org/wayback/available" in url:
            import urllib.parse
            q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("url", [""])[0].rstrip("/")
            snap = archived.get(q)
            ts = re.search(r"/web/(\d+)", snap).group(1) if snap else ""
            body = {"archived_snapshots": {"closest": {"available": True, "url": snap, "timestamp": ts,
                                                       "status": "200"}} if snap else {}}
            return 200, "application/json", json.dumps(body).encode(), url
        st = status.get(url)
        if st and st >= 400:
            return st, "text/html", b"", url
        tape.misses.append(url)
        raise ConnectionError("not captured in the live run")
    get.tape = tape
    return get, pages


class Tape:
    """The live run's own answers (raw/tape/index.jsonl, retest 5 F5): per URL, in the order they came: a stored
    (redacted) body with its status, an error, or a refusal (robots.txt, a host cooling down). With a tape the replay
    sees what the live run saw; without one (a case captured before this version) it falls back to the stored pages."""

    def __init__(self, case_dir: Path):
        import collections
        import gzip
        self.dir = case_dir / "raw" / "tape"
        self.queues: dict[str, collections.deque] = {}
        self.misses: list[str] = []
        self.used = 0
        idx = self.dir / "index.jsonl"
        self.present = idx.exists() and idx.stat().st_size > 0
        self._gzip = gzip
        self.case_dir = case_dir
        for line in (idx.read_text(encoding="utf-8").splitlines() if self.present else []):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            self.queues.setdefault(e["url"], collections.deque()).append(e)

    def _next(self, url: str, refusal: bool):
        q = self.queues.get(url)
        if not q:
            return None
        e = q[0]
        if bool(e.get("refused")) != refusal:
            return None
        if len(q) > 1:
            q.popleft()
        self.used += 1
        return e

    def refusal(self, url: str, purpose: str = ""):
        """Fetcher.before_request: refuse where the live run was refused (robots.txt, cooling down)."""
        from net import FetchRefused
        e = self._next(url, refusal=True)
        if e is not None:
            raise FetchRefused(f"refused in the live run ({e['refused']})")

    def answer(self, url: str):
        e = self._next(url, refusal=False)
        if e is None:
            return None
        if e.get("error"):
            raise ConnectionError(f"live run: {e['error']}")
        body = b""
        if e.get("body") and (self.dir / e["body"]).exists():
            body = self._gzip.decompress((self.dir / e["body"]).read_bytes())
        elif e.get("media"):
            hit = sorted(self.case_dir.glob(e["media"] + ".*"))
            body = hit[0].read_bytes() if hit else b""
        return int(e.get("status") or 200), e.get("ctype", ""), body, e.get("final") or url


def replay(case_dir: str | Path, key_path: str | Path | None = DEFAULT_KEY, work: Path | None = None) -> int:
    """Run the CURRENT code over the pages a LIVE case folder saved (no network), then check the answer key. The
    offline simulation can pass while the live run fails; a replay of the live run's own pages cannot."""
    import config
    from unittest import mock
    case_dir = Path(case_dir)
    if not case_dir.is_absolute() and not case_dir.exists():
        case_dir = config.CASES_DIR / case_dir
    if not (case_dir / "case.json").exists():
        print(f"FAIL: no case at {case_dir}. Run the ./lc lookup command first; it creates the case.")
        return 2
    live = json.loads((case_dir / "case.json").read_text())
    subj = live.get("subject", {})
    get, pages = _replay_network(case_dir)
    n_html = sum(1 for c, _ in pages.values() if c == "text/html")
    print(f"replaying {case_dir}: {len(pages)} stored responses ({n_html} with an HTML copy)")
    if pages and not n_html:
        print("  WARNING: no raw/html/ copies (captured before this version): pages replay as their stored text, "
              "so extractor fixes cannot help them. Run the live lookup again to capture HTML copies.")
    work = work or Path(tempfile.mkdtemp(prefix="replay-"))
    import crimerecord
    from llm import LLM, ReplayLLM
    from net import Fetcher
    tape = get.tape
    meta = live.get("meta") or live
    if tape.present:
        print(f"  replay tape: {sum(len(q) for q in tape.queues.values())} recorded answer(s) for "
              f"{len(tape.queues)} URL(s)")
    else:
        print("  WARNING: no replay tape (raw/tape/, captured before this version): search results, archive lookups "
              "and Qwen's answers were not recorded, so the replay cannot repeat the live run exactly. Run the live "
              "lookup again with this version.")
    if int(meta.get("pre_run_leads") or 0) > 1:
        print(f"  WARNING: the live case already had {meta['pre_run_leads']} leads before this run (a rerun on an "
              f"existing case): parity covers a fresh case only. Use a new --slug for a parity check.")
    old_run_date = identity.RUN_DATE
    with mock.patch.object(config, "CASES_DIR", work):
        facts = {k: subj[k] for k in ("court", "judge", "facility", "custody", "custody_state", "sentence") if subj.get(k)}
        c = Case.create(subj["name"], "crime", case_name=live.get("case_name") or f"{subj['name']}: record lookup",
                        aliases=subj.get("aliases", []), dob=subj.get("dob", ""), age_range=subj.get("age_range", ""),
                        location=subj.get("location", ""), slug=case_dir.name, case_numbers=subj.get("case_numbers", []),
                        **facts)
        # the live case's protected-name list (hashes only), so the replay's redaction scan is not vacuous
        c.meta["replay_of"] = str(case_dir)  # the case name is the live one: it is part of searches and prompts
        c.meta["redact_hashes"] = dict(live.get("redact_hashes") or {})
        c.meta["protected"] = list(live.get("protected") or [])
        if meta.get("run_date"):  # the live run's "today": ages and undated pages are judged the same way
            c.meta["run_date"] = meta["run_date"]
        c.save()
        f = Fetcher(c)
        f._raw_get = get
        f.robots_allows = lambda u: True
        f.sleep = lambda s: None
        if tape.present:
            f.before_request = tape.refusal
            f.cooling = lambda host: False  # the tape says where the live run was refused for cooling down
        f.use_trafilatura = meta.get("extractor") == "trafilatura"
        if f.use_trafilatura:
            try:
                import trafilatura  # noqa: F401
            except ImportError:
                print("  WARNING: the live run used trafilatura, which is not installed here: main-article text will "
                      "differ")
        llm_tape = case_dir / "raw" / "tape" / "llm.jsonl"
        llm = ReplayLLM(c, llm_tape) if llm_tape.exists() else LLM(enabled=False)
        if not llm_tape.exists() and tape.present:
            print("  note: the live run used no LLM (or recorded none): heuristics, as live")
        budget = int(meta.get("record_budget") or 40)
        try:
            crimerecord.run(c, f, llm, budget=budget)
        finally:
            identity.RUN_DATE = old_run_date
        if isinstance(llm, ReplayLLM):
            print(f"  Qwen answers replayed: {llm.hits}; prompts not on the tape: {llm.misses}")
        if tape.present:
            print(f"  tape answers used: {tape.used}; requests the live run never made: {len(tape.misses)}"
                  + (f" (e.g. {tape.misses[0]})" if tape.misses else ""))
        rows = _live_leads(case_dir)
        restored = restore_decisions(c, rows, case_dir)
        align_ids(c, rows)
        c.save()
        import report
        report.write(c)
        crimerecord.write_sheet(c)
        par = parity(rows, c)
        print(f"restored from the live case: {restored} rejection/namesake decision(s) whose source cannot be replayed")
        print("replay parity (live vs replay): " + "; ".join(f"{k} {a} vs {b}" for k, (a, b) in par.items())
              + ("  OK" if all(a == b for a, b in par.values()) else "  DIFFERENT"))
        return main(c.slug, key_path=key_path)


def counts(statuses) -> dict:
    st = list(statuses)
    return {"verified": st.count("verified"), "possible": st.count("namesake?"), "rejected": st.count("not-subject")}


def parity(rows: list[dict], c) -> dict:
    a, b = counts(r.get("status") for r in rows), counts(l.status for l in c.leads.values())
    return {k: (a[k], b[k]) for k in a}


def _key(url: str, type_: str, summary: str) -> tuple:
    return (url or "", type_ or "", re.sub(r"\W+", " ", (summary or "").lower()).strip()[:120])


def restore_decisions(c, rows: list[dict], case_dir: Path) -> int:
    """Rejected (not-subject) and possible-namesake leads of the live case whose decision the replay cannot repeat
    (the source answered only live, e.g. an API that is not stored, or a sealed record) are copied over with their
    lead id, so counts and labels match. Rows are already sealed: no other person's details are copied."""
    from store import Lead, Evidence
    have = {(l.source_url, l.status) for l in c.leads.values()}
    have_keys = {_key(l.source_url, l.type, l.summary) for l in c.leads.values()}
    n = 0
    for r in rows:
        if r.get("status") not in ("not-subject", "namesake?"):
            continue
        if _key(r.get("source_url"), r.get("type"), r.get("summary")) in have_keys:
            continue
        if r.get("status") == "not-subject" and (r.get("source_url"), "not-subject") in have and \
                sum(1 for x in rows if x.get("source_url") == r.get("source_url") and x.get("status") == "not-subject") <= \
                sum(1 for l in c.leads.values() if l.source_url == r.get("source_url") and l.status == "not-subject"):
            continue
        lid = r["lead_id"] if r["lead_id"] not in c.leads else c.next_id()
        parents = [p for p in (r.get("parent_ids") or "").split(";") if p in c.leads] or [min(c.leads)]
        c.leads[lid] = Lead(lid, ";".join(parents), c.slug, r["type"], r["summary"], r.get("source_url", ""),
                            r.get("source_tier", "T3"), r["status"], float(r.get("confidence") or 0.1),
                            r.get("found_by", "replay"), int(r.get("depth") or 1), r.get("created_at", ""),
                            (r.get("notes") or "") + "; restored from the live case (replay)")
        n += 1
    return n


def align_ids(c, rows: list[dict]) -> int:
    """Give replay leads the live case's lead ids (matched by source, type and summary), so lead L0079 in the live
    case is L0079 in the replay. Unmatched replay leads get ids after the live case's last id."""
    from store import Lead
    live_by_key: dict[tuple, str] = {}
    for r in rows:
        live_by_key.setdefault(_key(r.get("source_url"), r.get("type"), r.get("summary")), r["lead_id"])
    live_by_url_type: dict[tuple, list[str]] = {}
    for r in rows:
        live_by_url_type.setdefault((r.get("source_url") or "", r.get("type")), []).append(r["lead_id"])
    mapping, used = {}, set()
    for l in sorted(c.leads.values(), key=lambda x: x.lead_id):
        lid = live_by_key.get(_key(l.source_url, l.type, l.summary))
        if lid is None and l.source_url:
            cands = [x for x in live_by_url_type.get((l.source_url, l.type), []) if x not in used]
            lid = cands[0] if len(cands) == 1 else None
        if lid and lid not in used:
            mapping[l.lead_id] = lid
            used.add(lid)
    top = max([int(r["lead_id"][1:]) for r in rows if re.fullmatch(r"L\d+", r.get("lead_id", ""))] + [0])
    nxt = top
    for l in sorted(c.leads.values(), key=lambda x: x.lead_id):
        if l.lead_id not in mapping:
            nxt += 1
            mapping[l.lead_id] = f"L{nxt:04d}"
    new = {}
    for old, l in c.leads.items():
        l.lead_id = mapping[old]
        l.parent_ids = ";".join(mapping.get(p, p) for p in l.parents)
        new[l.lead_id] = l
    c.leads = dict(sorted(new.items()))
    for e in c.evidence:
        e.lead_id = mapping.get(e.lead_id, e.lead_id)
    return sum(1 for k, v in mapping.items() if k == v)


def _live_leads(case_dir: Path) -> list[dict]:
    import csv
    p = case_dir / "leads.csv"
    if not p.exists():
        return []
    with p.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    kp = DEFAULT_KEY
    if "--key" in sys.argv:
        kp = sys.argv[sys.argv.index("--key") + 1]
        args = [a for a in args if a != kp]
    if "--structure-only" in sys.argv:
        kp = None
    if "--replay" in sys.argv:
        # .venv/bin/python tools/check_watts.py --replay cases/christopher-watts-record
        sys.exit(replay(args[0] if args else "christopher-watts-record", key_path=kp))
    sys.exit(main(*(args[:1] or ["christopher-watts-record"]), key_path=kp))
