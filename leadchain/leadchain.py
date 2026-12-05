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
  leadchain.py report     <case>      (also prospect.md for sales, and the Obsidian note)
  leadchain.py graph      <case>
  leadchain.py list
Exit codes: 0 ok · 2 usage · 3 guardrail refusal · 4 LLM unavailable · 5 run failed (job marked failed)
"""
from __future__ import annotations

import argparse
import json
import sys

import config
from guardrails import GuardrailError, check_no_banned_modules
from llm import LLM, LLMUnavailable
from store import Case, list_cases


def _case(args) -> Case:
    return Case(args.case)


def _llm(args) -> LLM:
    return LLM(enabled=not getattr(args, "no_llm", False))


def cmd_new_case(a):
    c = Case.create(a.name, a.profile, case_name=a.case_name or "", aliases=a.alias or [],
                    usernames=a.username or [], dob=a.dob or "", age_range=a.age_range or "",
                    location=a.location or "", employer=a.employer or "", role=a.role or "",
                    company=a.company or "", domain=a.domain or "", slug=a.slug or "")
    print(f"created case {c.slug} at {c.dir}")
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
                 wmn_sites=a.wmn_sites, maigret_top=a.maigret_top)
    print(json.dumps(res, indent=2))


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


def cmd_report(a):
    import graph, obsidian, report
    c = _case(a)
    c.recompute_statuses()
    print("report:", report.write(c))
    if c.profile == "sales-prospect":
        print("prospect:", report.write_prospect(c))
    print("graph:", graph.write(c))
    if not a.no_obsidian:
        print("obsidian:", obsidian.write(c))
    c.save()


def cmd_graph(a):
    import graph
    print(graph.write(_case(a)))


def cmd_list(a):
    for s in list_cases():
        c = Case(s)
        v = sum(1 for l in c.leads.values() if l.status == "verified")
        print(f"{s:40} {c.profile:16} leads={len(c.leads):4} verified={v}")


def main(argv=None):
    check_no_banned_modules()
    p = argparse.ArgumentParser(prog="leadchain", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("new-case")
    s.add_argument("--name", required=True, help="full name of the subject / decision-maker")
    s.add_argument("--profile", required=True, choices=["crime", "sales-prospect", "client-research"])
    s.add_argument("--case-name")
    s.add_argument("--alias", action="append")
    s.add_argument("--username", action="append")
    s.add_argument("--dob")
    s.add_argument("--age-range")
    s.add_argument("--location")
    s.add_argument("--employer")
    s.add_argument("--role", help="crime: charged|convicted|official|public-figure (anything else gets no footprint)")
    s.add_argument("--company")
    s.add_argument("--domain")
    s.add_argument("--photo", help="photo for reverse-image provenance only")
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
        if name == "expand":
            s.add_argument("--depth", type=int, default=config.DEFAULT_DEPTH_CAP)
            s.add_argument("--budget", type=int, default=config.DEFAULT_BUDGET)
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
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("graph")
    s.add_argument("case")
    s.set_defaults(fn=cmd_graph)

    s = sub.add_parser("list")
    s.set_defaults(fn=cmd_list)

    a = p.parse_args(argv)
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
