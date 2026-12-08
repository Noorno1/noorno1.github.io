#!/usr/bin/env python3
"""LeadChain CLI — public-footprint research with lead chains.

  leadchain.py new-case   --name "Christopher Watts" --profile crime --case-name "Watts family murders" ...
  leadchain.py add-person <case> --name "..." --role victim|relative|minor|witness|convicted|official|...
  leadchain.py add        <case> --type claim --summary "..." --parent L0001 --url https://...
  leadchain.py link       <case> PARENT CHILD
  leadchain.py set-status <case> L0007 verified|dead|open|needs-public-confirm
  leadchain.py expand     <case> [--depth 4] [--budget 60] [--no-llm]
  leadchain.py footprint  <case> [--person NAME] [--no-usernames]
  leadchain.py records    <case>      leadchain.py media <case>
  leadchain.py image      <case> --photo PATH | --url URL
  leadchain.py report     <case>      (report.md, dossier.pdf, graph.html, prospect.md for sales, Obsidian note)
  leadchain.py dossier    <case> [--out ~/Downloads/case.pdf]   (the downloadable case file PDF)
  leadchain.py graph      <case>
  leadchain.py lookup     --name "Full Name" [--dob 1985-04-17] [--location "City, Country"] [--footprint]
  leadchain.py record     <case>      (criminal-record sheet: record.md)
  leadchain.py set-role   <case> charged|convicted|official|public-figure|...
  leadchain.py platforms   (every platform and country covered)
  leadchain.py evidence discover <case> [--sources all|courtlistener,statecourt,...] [--budget 40]
  leadchain.py evidence list <case> [--kind bodycam] [--status agency-released]
  leadchain.py evidence fetch <case> E0001 [E0002 ...]   (public records with a licence that allows a copy only)
  leadchain.py evidence pack <case>                       (cases/<slug>/evidence-pack/)
  leadchain.py evidence request-draft <case> "Agency" --items E0003 ...   (a draft file; never sent)
  leadchain.py list
  leadchain.py run --name "Full Name" --profile crime|sales-prospect|client-research [--role subject] [--alias A]
                   [--dob D] [--location L] [--case-number N] [--minutes 18] [--no-llm] [--refresh]   (v2)
  leadchain.py replay <slug>      (v2: replay from tapes; live and replay verified sets must be identical)
Exit codes (run/replay): 0 ok · 2 low coverage (< 50% critical facts) · 3 leak or rule violation · 5 replay differs
Exit codes (others): 0 ok · 2 usage · 3 guardrail refusal · 4 LLM unavailable · 5 run failed (job marked failed)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import config
from guardrails import GuardrailError, check_no_banned_modules, check_path
from llm import LLM, LLMUnavailable
from store import Case, backup, list_cases


def _case(args) -> Case:
    return Case(args.case)


def _llm(args) -> LLM:
    return LLM(enabled=not getattr(args, "no_llm", False))


FACT_ARGS = ("court", "judge", "facility", "custody", "custody_state", "sentence")


def _facts(a) -> dict:
    """Known case facts from the command line (identity anchors)."""
    return {k: getattr(a, k, None) or "" for k in FACT_ARGS}


def _fact_args(s):
    s.add_argument("--court", help='known court, e.g. "Weld County District Court" (identity anchor)')
    s.add_argument("--judge", help="known judge (identity anchor)")
    s.add_argument("--facility", help='known custody facility, e.g. "Dodge Correctional Institution"')
    s.add_argument("--custody", choices=["state", "federal", "county", "none"], help="known custody type")
    s.add_argument("--custody-state", help="US state the subject is held in (e.g. WI)")
    s.add_argument("--sentence", help='known sentence, e.g. "five life sentences without parole"')


def cmd_new_case(a):
    c = Case.create(a.name, a.profile, case_name=a.case_name or "", aliases=a.alias or [],
                    usernames=a.username or [], dob=a.dob or "", age_range=a.age_range or "",
                    location=a.location or "", employer=a.employer or "", role=a.role or "",
                    company=a.company or "", domain=a.domain or "", slug=a.slug or "",
                    country=a.country or "", case_numbers=a.case_number or [], **_facts(a))
    import intl
    cc = c.subject.get("country")
    print(f"created case {c.slug} at {c.dir} (country: {intl.COUNTRIES[cc]['name'] if cc else 'not set — add --country for local sources'})")
    if a.photo:
        import image_provenance
        image_provenance.add_to_case(c, photo=a.photo)
        c.save()


def cmd_add_person(a):
    c = _case(a)
    c.add_person(a.name, a.role, a.redact_as or "", a.alias or [])
    c.save()
    print(f"added {a.name} as {a.role}")


def cmd_add(a):
    c = _case(a)
    l = c.add_lead(a.type, a.summary, a.parent or [min(c.leads)], source_url=a.url or "", found_by="manual",
                   confidence=a.confidence, notes=a.notes or "")
    c.save()
    print(f"{l.lead_id} {l.type} {l.source_tier} {l.status}")


def cmd_link(a):
    c = _case(a)
    c.link(a.parent, a.child)
    c.save()
    print(f"linked {a.parent} -> {a.child}")


def cmd_set_status(a):
    c = _case(a)
    c.set_status(a.lead_id, a.status, a.note or "")
    c.save()
    print(f"{a.lead_id} -> {c.leads[a.lead_id].status}")


def cmd_expand(a):
    from expand import expand
    c = _case(a)
    res = expand(c, _llm(a), depth_cap=a.depth, budget=a.budget, usernames=not a.no_usernames,
                 wmn_sites=a.wmn_sites, maigret_top=a.maigret_top, tape=True)
    print(json.dumps(res, indent=2))
    if getattr(a, "evidence", False):
        c = _case(a)
        _evidence_discover(c, "all", a.evidence_budget, _llm(a))
        _final_scan(c)


def _module_job(a, kind, fn):
    from expand import run_job
    from net import Fetcher
    c = _case(a)
    llm = _llm(a)

    def body(job):
        llm.health()
        res = fn(c, Fetcher(c), llm)
        job.step(kind, res)
        return res
    print(json.dumps(run_job(c, kind, {"module": kind}, body), indent=2, default=str))


def cmd_footprint(a):
    import footprint
    _module_job(a, "footprint", lambda c, f, llm: footprint.run(
        c, f, llm, a.person, usernames=not a.no_usernames, wmn_sites=a.wmn_sites, maigret_top=a.maigret_top))


def cmd_records(a):
    import records
    _module_job(a, "records", lambda c, f, llm: records.run(c, f, llm))


def cmd_media(a):
    import media
    _module_job(a, "media", lambda c, f, llm: media.run(c, f, llm, historic=a.historic))


def cmd_image(a):
    import image_provenance
    c = _case(a)
    leads = image_provenance.add_to_case(c, photo=a.photo, url=a.url)
    c.save()
    for l in leads:
        print(l.lead_id, l.summary[:120], l.source_url)


def _dossier(c, required: bool = False):
    """Write cases/<slug>/dossier.pdf. Optional unless required (the dossier command)."""
    try:
        import dossier
    except ImportError as e:
        msg = f"dossier.pdf not written: {e}. Install it with ./install.sh (adds reportlab to .venv)."
        if required:
            raise SystemExit(msg)
        print(msg, file=sys.stderr)
        return None
    return dossier.write(c)


def _final_scan(c, extra_paths=()) -> dict:
    """Bug 5: the last step of every build. Any protected name (minor, victim's relative, private witness) still in
    an output (report, record sheet, PDF text, graph, leads/evidence CSV, Obsidian note) fails the build (exit 3)."""
    import protect
    c.save()  # leads.csv / evidence.csv get the latest redact list before they are scanned
    extra = {}
    try:
        import dossier
        if dossier.LAST_TEXT and getattr(dossier, "LAST_CASE", "") == str(c.dir):
            extra["dossier.pdf (text drawn into the PDF)"] = "\n".join(dossier.LAST_TEXT)
    except ImportError:
        pass
    for p in extra_paths:
        if p and Path(p).exists():
            extra[Path(p).name] = Path(p).read_text(encoding="utf-8", errors="replace")
    res = protect.scan(c, extra)
    c.save()
    if res["leaks"]:
        print("REDACTION SCAN: FAIL — protected names still present in: " +
              "; ".join(f"{k} ({', '.join(v)})" for k, v in res["leaks"].items()), file=sys.stderr)
        for k, strings in res.get("strings", {}).items():  # console only: the exact strings that failed
            for st in strings:
                print(f"  {k}: {st!r}", file=sys.stderr)
        raise SystemExit(3)
    print(f"redaction scan: PASS ({len(res['checked'])} outputs checked, {res['names_on_list']} protected "
          f"name variants on the redact list)", file=sys.stderr)
    return res


def cmd_report(a):
    import graph, obsidian, report
    c = _case(a)
    c.recompute_statuses()
    print("report:", report.write(c))
    import briefs
    if c.profile == "sales-prospect":
        print("prospect:", report.write_prospect(c))
        print("outreach card (DRAFT opener, never sent):", briefs.write_outreach_card(c))
    elif c.profile == "crime":
        print("scribe brief:", briefs.write_scribe_brief(c))
    if not a.no_pdf:
        print("case file:", _dossier(c))
    print("graph:", graph.write(c))
    note = None
    if not a.no_obsidian:
        note = obsidian.write(c, vault=a.vault)
        print("obsidian:", note)
    _final_scan(c, [note])


def cmd_dossier(a):
    c = _case(a)
    path = _dossier(c, required=True)
    if a.out:
        import shutil
        out = check_path(Path(a.out).expanduser(), write=True)
        if out.exists():
            backup(out)
        shutil.copy2(path, out)
        print(out)
    print(path)


def cmd_graph(a):
    import graph
    print(graph.write(_case(a)))


def cmd_platforms(a):
    import platforms
    print(platforms.show_registry())
    import intl
    print(f"\nCountries with local court, company-register, news and Wikipedia sources: {len(intl.COUNTRIES)}")
    print("  " + ", ".join(f"{c['name']} ({k})" for k, c in intl.COUNTRIES.items()))


def cmd_set_role(a):
    from guardrails import FOOTPRINT_ROLES, PROTECTED_ROLES
    c = _case(a)
    allowed = set().union(*FOOTPRINT_ROLES.values()) | PROTECTED_ROLES | {"unknown"}
    if a.role not in allowed:
        raise SystemExit(f"role must be one of {sorted(allowed)}")
    old = c.subject.get("role")
    c.meta["subject"]["role"] = a.role
    c.meta.setdefault("role_history", []).append({"from": old, "to": a.role, "at": __import__("store").now_iso(),
                                                  "by": "user", "note": a.note or ""})
    c.save()
    print(f"{c.subject['name']}: role {old} -> {a.role}")


def _record_job(c, llm, budget):
    from expand import run_job
    from net import Fetcher
    import crimerecord

    def body(job):
        llm.health()
        f = Fetcher(c)
        # retest 5, F5: record what this run saw (redacted answers, errors, refusals, Qwen's answers) and its date,
        # so tools/check_watts.py --replay repeats it exactly
        from datetime import date
        c.meta["run_date"] = date.today().isoformat()
        c.meta["pre_run_leads"] = len(c.leads)  # a replay can repeat a fresh case only
        f.start_tape()
        if getattr(llm, "enabled", False) and hasattr(llm, "start_tape"):
            llm.start_tape(c)
        res = crimerecord.run(c, f, llm, budget=budget)
        if f.count == 0 and f.errors > 0:
            raise RuntimeError(f"no public source was reachable ({f.errors} network errors); job NOT finished")
        job.step("record", res)
        return res
    return run_job(c, "record", {"budget": budget}, body)


def cmd_record(a):
    c = _case(a)
    res = _record_job(c, _llm(a), a.budget)
    print(json.dumps(res, indent=2, default=str))
    print((c.dir / "record.md").read_text())


def cmd_lookup(a):
    """One step: name (+ identifiers) -> crime case -> record sheet, report, graph."""
    import graph, obsidian, report
    from store import slugify
    slug = a.slug or slugify(a.name) + "-record"
    try:
        c = Case(slug)
        for k, v in (("dob", a.dob), ("age_range", a.age_range), ("location", a.location)):
            if v:
                c.meta["subject"][k] = v
        if a.country:
            import intl
            c.meta["subject"]["country"] = intl.resolve(a.country) or c.meta["subject"].get("country", "")
        for al in a.alias or []:
            if al not in c.meta["subject"].setdefault("aliases", []):
                c.meta["subject"]["aliases"].append(al)
        for k, v in _facts(a).items():
            if v:
                c.meta["subject"][k] = v
        for n in a.case_number or []:
            c.meta["subject"].setdefault("case_numbers", [])
            if n not in c.meta["subject"]["case_numbers"]:
                c.meta["subject"]["case_numbers"].append(n)
        if c.meta.get("subject_redaction_damage"):
            # A1: an older version redacted the subject's own name in the stored pages and leads; start again
            dest = c.reset_for_rerun("an older redactor replaced the subject's own name or a common word; stored "
                                     "pages re-fetched")
            print(f"case {c.slug}: the stored pages and leads were over-redacted by an older version (the subject's "
                  f"own name, or a word such as 'The'). The case was copied to {dest} and is being rebuilt.",
                  file=sys.stderr)
        c.save()
    except FileNotFoundError:
        c = Case.create(a.name, "crime", case_name=f"{a.name}: record lookup", aliases=a.alias or [], dob=a.dob or "",
                        age_range=a.age_range or "", location=a.location or "", role="unknown", slug=slug,
                        country=a.country or "", case_numbers=a.case_number or [], **_facts(a))
    print(f"case {c.slug} — searching records for {a.name}…", file=sys.stderr)
    res = _record_job(c, _llm(a), a.budget)
    role = res.get("suggested_role")
    if a.footprint and role:
        cmd_set_role(argparse.Namespace(case=c.slug, role=role, note="from matched, verified record events (lookup --footprint)"))
        from expand import expand
        c = Case(c.slug)
        print(json.dumps(expand(c, _llm(a), budget=a.budget), indent=2))
    c = Case(c.slug)
    if getattr(a, "evidence", False):
        try:
            _evidence_discover(c, "all", getattr(a, "evidence_budget", 40), _llm(a))
            c = Case(c.slug)
        except GuardrailError as e:  # e.g. the subject is not (yet) established as a charged/convicted person
            print(f"evidence catalog not run: {e}", file=sys.stderr)
    report.write(c)
    import briefs
    brief = briefs.write_scribe_brief(c)
    pdf = _dossier(c)
    graph.write(c)
    note = obsidian.write(c, vault=a.vault) if not a.no_obsidian else None
    _final_scan(c, [note])
    print((c.dir / "record.md").read_text())
    print(f"\nFiles: {c.dir / 'record.md'} · {brief} · {c.dir / 'report.md'} · {c.dir / 'graph.html'}"
          + (f" · {pdf}" if pdf else ""))
    from crimerecord import verification_alarm
    alarm = verification_alarm(c)
    if alarm:  # never pass quietly: 0 verified (exit 4; exit 3 is kept for a real redaction leak)
        bar = "!" * 78
        print(f"\n{bar}\n{alarm}\n{bar}", file=sys.stderr)
        sys.exit(4)


def _evidence_discover(c, sources: str, budget: int, llm) -> dict:
    from evidence import core
    names = None if sources in ("", "all") else [x.strip() for x in sources.split(",") if x.strip()]
    try:
        rep = core.discover(c, names, budget, llm)
    except ValueError as e:
        print(f"usage: {e}", file=sys.stderr)
        sys.exit(2)
    for s in rep["sources"].values():
        print("  " + s["summary"], file=sys.stderr)
    matched = sum(1 for i in core.list_items(c) if i.identity_status == "matched")
    print(f"evidence: {len(core.list_items(c))} item(s) catalogued, {matched} identity-matched, nothing downloaded "
          f"(use: ./lc evidence fetch {c.slug} ITEM_ID). See {c.dir / 'EVIDENCE.md'}", file=sys.stderr)
    return rep


def cmd_evidence(a):
    """lc evidence: catalog primary evidence from lawful public sources (no downloads unless `fetch`)."""
    from evidence import core
    c = _case(a)
    if a.ev == "discover":
        llm = LLM(enabled=not a.no_llm)
        _evidence_discover(c, a.sources, a.budget, llm)
    elif a.ev == "list":
        for i in core.list_items(c, a.kind or "", a.status or ""):
            print(f"{i.item_id}\t{i.kind}\t{i.identity_status}\t{i.public_record_status}\t{i.licence}\t"
                  f"{'fetched' if i.fetched else '-'}\t{c.redact_output(i.title)[:90]}\t{i.url}")
    elif a.ev == "fetch":
        for iid, ok, why in core.fetch(c, a.item_ids):
            print(f"{iid}: {why}")
    elif a.ev == "pack":
        print("evidence pack:", core.pack(c))
    elif a.ev == "request-draft":
        path = core.request_draft(c, a.agency, a.items or [], fee_cap=a.fee_cap)
        print(f"DRAFT written (not sent): {path}\nReview it and send it yourself; LeadChain never sends requests.")
    _final_scan(c)


def cmd_seed_pack(a):
    """Import a crime research pack's sources as leads; `expand` then fetches them."""
    import seed_pack
    from store import slugify
    slug = a.case or slugify(Path(a.pack).expanduser().resolve().name)
    try:
        c = Case(slug)
    except FileNotFoundError:
        raise RuntimeError(f"no case '{slug}': create it first (./lc new-case ... --slug {slug}) or pass --case") from None
    res = seed_pack.run(c, Path(a.pack))
    c.save()
    print(json.dumps(res, indent=2))
    print(f"next: ./lc expand {c.slug} --depth 3 --budget {max(40, res['added'] + 20)}", file=sys.stderr)


def cmd_queue_job(a):
    """Write a Hermes queue job (.job) that runs expand for a case with depth/budget caps."""
    import hermes
    c = _case(a)
    path = hermes.write_job(c, depth=a.depth, budget=a.budget, max_handles=a.max_handles,
                            handle_seconds=a.handle_seconds, no_llm=a.no_llm, out_dir=a.out)
    print(path)


def cmd_darkweb(a):
    """Section D: dark-web TEXT leads via the robin-safe container. Off unless darkweb.enabled AND Robin is present;
    refused when isolation is not proven, a cloud LLM key is set, or the subject is not allow-listed."""
    import darkweb
    try:
        c = _case(a)
    except FileNotFoundError as e:
        print(f"darkweb: {e}", file=sys.stderr)
        sys.exit(2)
    res = darkweb.run(c, budget=a.budget)  # a refusal is a GuardrailError: "REFUSED (guardrail): ...", exit 3
    print(json.dumps(res, indent=2))
    print(f"leads: {c.dir / 'darkweb' / 'leads.jsonl'} (T4, needs-public-confirm, never verified); "
          f"log: {c.dir / 'darkweb' / 'query-log.jsonl'}")


def cmd_run(a):
    """LeadChain v2: one bounded run of one case (see DESIGN.md). Exit 0 ok, 2 low coverage, 3 leak/rule."""
    import pipeline
    from store import slugify
    profile = a.profile
    role = a.role or ("subject" if profile == "crime" else "")
    slug = a.slug or slugify(a.company if (profile != "crime" and a.company) else a.name)
    try:
        c = Case(slug)
        s = c.meta["subject"]
        for al in a.alias or []:
            if al not in s.setdefault("aliases", []):
                s["aliases"].append(al)
        for k, v in (("dob", a.dob), ("location", a.location), ("maiden_names", a.maiden), ("married_names", a.married)):
            if v:
                s[k] = v
        for n in a.case_number or []:
            if n not in s.setdefault("case_numbers", []):
                s["case_numbers"].append(n)
        c.save()
    except FileNotFoundError:
        c = Case.create(a.name, profile, case_name=a.case_name or "", aliases=a.alias or [], dob=a.dob or "",
                        location=a.location or "", role="unknown" if profile == "crime" else "", slug=slug,
                        country=a.country or "", case_numbers=a.case_number or [], company=a.company or "",
                        domain=a.domain or "", **_facts(a))
        if a.maiden or a.married:
            c.meta["subject"]["maiden_names"] = a.maiden or []
            c.meta["subject"]["married_names"] = a.married or []
            c.save()
    for spec in a.protect or []:  # e.g. --protect "victim:Full Name" (stored as hashes only)
        prole, _, pname = spec.partition(":")
        if prole and pname:
            c.add_person(pname.strip(), prole.strip())
    c.save()
    print(f"case {c.slug}: {profile} run, budget {a.minutes:g} min, LLM {'off' if a.no_llm else 'Qwen'}", file=sys.stderr)
    man = pipeline.run(c, _llm(a), minutes=a.minutes, cli_role=role, refresh=a.refresh)
    _print_manifest(man)
    sys.exit(man["exit_code"])


def _print_manifest(man: dict):
    cov = man.get("coverage") or {}
    print(f"\n== {man['slug']} ({man['mode']}) ==")
    print(f"critical facts verified: {cov.get('verified', 0)}/{cov.get('total', 0)} ({round(100 * cov.get('share', 0))}%)")
    for i in cov.get("items", []):
        print(f"  [{'x' if i['verified'] else ' '}] {i['label']}" + (f": {i['value']}" if i["verified"] else ""))
    print(f"namesakes sealed: {man.get('sealed_namesakes', 0)} · dropped as noise: "
          + (", ".join(f"{k} {v}" for k, v in sorted((man.get('dropped') or {}).items())) or "none"))
    for k, v in sorted((man.get("skipped") or {}).items()):
        print(f"skipped {k}: {v}")
    print(f"time: {man.get('seconds')}s · fetches: {(man.get('fetch') or {}).get('requests')}")
    for k, v in sorted((man.get("files") or {}).items()):
        print(f"  {k}: {v}")
    print(f"exit {man['exit_code']}: {man.get('exit_reason')}")


def cmd_replay(a):
    """Replay a v2 run from its tapes (no network, no Qwen) and compare the verified sets (R5)."""
    import pipeline
    man, parity = pipeline.replay(a.case)
    _print_manifest(man)
    print(f"\nreplay parity: {'IDENTICAL' if parity['identical'] else 'DIFFERENT'} "
          f"(live {parity['verified_live']} verified, replay {parity['verified_replay']})")
    for x in parity["only_live"]:
        print(f"  only live:   {x}")
    for x in parity["only_replay"]:
        print(f"  only replay: {x}")
    code = man["exit_code"]
    if not parity["identical"] and code == 0:
        code = 5
    sys.exit(code)


def cmd_list(a):
    for s in list_cases():
        c = Case(s)
        v = sum(1 for l in c.leads.values() if l.status == "verified")
        ns = sum(1 for l in c.leads.values() if l.status == "namesake?")
        print(f"{s:40} {c.profile:16} leads={len(c.leads):4} verified={v} namesakes={ns}")


def main(argv=None):
    check_no_banned_modules()
    p = argparse.ArgumentParser(prog="leadchain", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("run", help="v2: one bounded run of a case (crime / sales-prospect / client-research)")
    s.add_argument("--name", required=True, help="crime: the case subject; prospects: the decision maker")
    s.add_argument("--profile", required=True, choices=["crime", "sales-prospect", "client-research"])
    s.add_argument("--role", help="crime: charged|convicted|subject (default subject; inferred from verified "
                                  "sources when they show it)")
    s.add_argument("--alias", action="append")
    s.add_argument("--maiden", action="append", help="maiden name(s): family name only, e.g. --maiden Smith")
    s.add_argument("--married", action="append", help="married family name(s)")
    s.add_argument("--dob")
    s.add_argument("--location")
    s.add_argument("--country")
    s.add_argument("--case-number", action="append")
    s.add_argument("--case-name")
    s.add_argument("--company")
    s.add_argument("--domain")
    s.add_argument("--protect", action="append", metavar="ROLE:NAME",
                   help="a protected person to redact everywhere (victim|minor|relative|witness), stored as hashes")
    _fact_args(s)
    s.add_argument("--slug")
    s.add_argument("--minutes", type=float, default=18.0, help="time budget (default 18)")
    s.add_argument("--no-llm", action="store_true")
    s.add_argument("--refresh", action="store_true", help="ignore the page cache of earlier runs")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("replay", help="v2: replay a run from its tapes and compare the verified sets")
    s.add_argument("case")
    s.set_defaults(fn=cmd_replay)

    s = sub.add_parser("new-case")
    s.add_argument("--name", required=True, help="full name of the subject / decision-maker")
    s.add_argument("--profile", required=True, choices=["crime", "sales-prospect", "client-research"])
    s.add_argument("--case-name")
    s.add_argument("--alias", action="append")
    s.add_argument("--username", action="append")
    s.add_argument("--dob")
    s.add_argument("--age-range")
    s.add_argument("--location")
    s.add_argument("--country", help="country name or ISO code (UK, AE, IN, DE, ...); guessed from --location if omitted")
    s.add_argument("--employer")
    s.add_argument("--role", help="crime: charged|convicted|official|public-figure (anything else gets no footprint)")
    s.add_argument("--company")
    s.add_argument("--domain")
    s.add_argument("--photo", help="photo for reverse-image provenance only")
    s.add_argument("--case-number", action="append", help="known court case number (an identity anchor), repeatable")
    _fact_args(s)
    s.add_argument("--slug")
    s.set_defaults(fn=cmd_new_case)

    s = sub.add_parser("add-person")
    s.add_argument("case")
    s.add_argument("--name", required=True)
    s.add_argument("--role", required=True)
    s.add_argument("--redact-as")
    s.add_argument("--alias", action="append")
    s.set_defaults(fn=cmd_add_person)

    s = sub.add_parser("add")
    s.add_argument("case")
    s.add_argument("--type", required=True)
    s.add_argument("--summary", required=True)
    s.add_argument("--parent", action="append")
    s.add_argument("--url")
    s.add_argument("--notes")
    s.add_argument("--confidence", type=float, default=0.3)
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("link")
    s.add_argument("case")
    s.add_argument("parent")
    s.add_argument("child")
    s.set_defaults(fn=cmd_link)

    s = sub.add_parser("set-status")
    s.add_argument("case")
    s.add_argument("lead_id")
    s.add_argument("status")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_set_status)

    for name, fn in (("expand", cmd_expand), ("footprint", cmd_footprint), ("records", cmd_records),
                     ("media", cmd_media)):
        s = sub.add_parser(name)
        s.add_argument("case")
        s.add_argument("--no-llm", action="store_true", help="heuristic relevance instead of the local LLM")
        if name in ("expand", "footprint"):
            s.add_argument("--no-usernames", action="store_true")
            s.add_argument("--wmn-sites", type=int, default=0, help="limit WhatsMyName sites (0 = all)")
            s.add_argument("--maigret-top", type=int, default=300)
            s.add_argument("--max-handles", type=int, default=config.MAX_HANDLES,
                           help="usernames to sweep (default %(default)s)")
            s.add_argument("--handle-seconds", type=float, default=config.HANDLE_SECONDS,
                           help="time budget per username across all checkers (default %(default)s)")
        if name == "expand":
            s.add_argument("--depth", type=int, default=config.DEFAULT_DEPTH_CAP)
            s.add_argument("--budget", type=int, default=config.DEFAULT_BUDGET)
            s.add_argument("--evidence", action="store_true", help="then catalog primary evidence (lc evidence "
                           "discover; nothing is downloaded)")
            s.add_argument("--evidence-budget", type=int, default=40)
        if name == "footprint":
            s.add_argument("--person")
        if name == "media":
            s.add_argument("--historic", action="store_true", help="also search Chronicling America")
        s.set_defaults(fn=fn)

    s = sub.add_parser("image")
    s.add_argument("case")
    s.add_argument("--photo")
    s.add_argument("--url")
    s.set_defaults(fn=cmd_image)

    s = sub.add_parser("report")
    s.add_argument("case")
    s.add_argument("--no-obsidian", action="store_true")
    s.add_argument("--vault", help="Obsidian vault folder (default from config: %s)" % config.OBSIDIAN_DIR)
    s.add_argument("--no-pdf", action="store_true", help="skip dossier.pdf")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("dossier", help="write the downloadable case file, cases/<slug>/dossier.pdf")
    s.add_argument("case")
    s.add_argument("--out", help="also copy the PDF here (e.g. ~/Downloads/case.pdf)")
    s.set_defaults(fn=cmd_dossier)

    s = sub.add_parser("graph")
    s.add_argument("case")
    s.set_defaults(fn=cmd_graph)

    s = sub.add_parser("lookup", help="name in, criminal-record sheet out (crime profile)")
    s.add_argument("--name", required=True)
    s.add_argument("--alias", action="append")
    s.add_argument("--dob", help="YYYY-MM-DD; used to rule out namesakes")
    s.add_argument("--age-range", help="e.g. 30-40")
    s.add_argument("--location", help="city, state/region, country")
    s.add_argument("--country")
    s.add_argument("--case-number", action="append", help="known court case number (an identity anchor), repeatable")
    _fact_args(s)
    s.add_argument("--slug")
    s.add_argument("--budget", type=int, default=40, help="max pages fetched")
    s.add_argument("--footprint", action="store_true",
                   help="if matched, verified sources show a charge or conviction, continue into the full footprint")
    s.add_argument("--evidence", action="store_true",
                   help="then catalog primary evidence (lc evidence discover; nothing is downloaded)")
    s.add_argument("--evidence-budget", type=int, default=40)
    s.add_argument("--no-llm", action="store_true")
    s.add_argument("--no-obsidian", action="store_true")
    s.add_argument("--vault", help="Obsidian vault folder (default from config: %s)" % config.OBSIDIAN_DIR)
    s.set_defaults(fn=cmd_lookup)

    s = sub.add_parser("record", help="criminal-record search for an existing crime case")
    s.add_argument("case")
    s.add_argument("--budget", type=int, default=40)
    s.add_argument("--no-llm", action="store_true")
    s.set_defaults(fn=cmd_record)

    s = sub.add_parser("set-role", help="change the subject's role (e.g. after checking the record sheet)")
    s.add_argument("case")
    s.add_argument("role")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_set_role)

    s = sub.add_parser("platforms", help="list every platform and country LeadChain covers")
    s.set_defaults(fn=cmd_platforms)

    s = sub.add_parser("seed-pack", help="import the sources of a crime research pack (markdown/CSV) as leads")
    s.add_argument("pack", help="case pack folder")
    s.add_argument("--case", help="case slug (default: the pack folder's name)")
    s.set_defaults(fn=cmd_seed_pack)

    s = sub.add_parser("queue-job", help="write a Hermes queue .job that runs expand with depth/budget caps")
    s.add_argument("case")
    s.add_argument("--depth", type=int, default=3)
    s.add_argument("--budget", type=int, default=80)
    s.add_argument("--max-handles", type=int, default=config.MAX_HANDLES)
    s.add_argument("--handle-seconds", type=float, default=config.HANDLE_SECONDS)
    s.add_argument("--no-llm", action="store_true")
    s.add_argument("--out", help="queue folder (default: config [hermes] queue_dir)")
    s.set_defaults(fn=cmd_queue_job)

    s = sub.add_parser("darkweb", help="dark-web text leads via robin-safe (OFF by default; T4, never verified)")
    s.add_argument("case")
    s.add_argument("--budget", type=int, default=4, help="at most this many queries")
    s.set_defaults(fn=cmd_darkweb)
    s = sub.add_parser("list")
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("evidence", help="catalog primary evidence from lawful public sources (see EVIDENCE.md)")
    ev = s.add_subparsers(dest="ev", required=True)
    e = ev.add_parser("discover", help="search the sources and write the catalog (no downloads)")
    e.add_argument("case")
    e.add_argument("--sources", default="all",
                   help="all, or a comma list of: courtlistener,statecourt,agency,mugshot,youtube,archive,muckrock")
    e.add_argument("--budget", type=int, default=40, help="max requests across all sources")
    e.add_argument("--no-llm", action="store_true", help="keyword rules only (Qwen is used only for video kinds)")
    e.set_defaults(fn=cmd_evidence)
    e = ev.add_parser("list", help="list catalogued items")
    e.add_argument("case")
    e.add_argument("--kind")
    e.add_argument("--status", help="a record status, identity status, licence, or 'fetched'")
    e.set_defaults(fn=cmd_evidence)
    e = ev.add_parser("fetch", help="download items that are public records with a licence that allows a copy")
    e.add_argument("case")
    e.add_argument("item_ids", nargs="+")
    e.set_defaults(fn=cmd_evidence)
    e = ev.add_parser("pack", help="write cases/<slug>/evidence-pack/ (files, manifest.json, CSV, EVIDENCE.md)")
    e.add_argument("case")
    e.set_defaults(fn=cmd_evidence)
    e = ev.add_parser("request-draft", help="write a records-request DRAFT to drafts/ (never sent)")
    e.add_argument("case")
    e.add_argument("agency")
    e.add_argument("--items", nargs="*", default=[])
    e.add_argument("--fee-cap", type=int, default=25, help="ask for a quote before any fee above this (USD)")
    e.set_defaults(fn=cmd_evidence)

    a = p.parse_args(argv)
    if getattr(a, "max_handles", None) is not None:
        config.MAX_HANDLES = a.max_handles
        config.HANDLE_SECONDS = a.handle_seconds
    try:
        a.fn(a)
    except GuardrailError as e:
        print(f"REFUSED (guardrail): {e}", file=sys.stderr)
        return 3
    except LLMUnavailable as e:
        print(f"FAILED (LLM): {e}", file=sys.stderr)
        return 4
    except RuntimeError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 5
    return 0


if __name__ == "__main__":
    sys.exit(main())
