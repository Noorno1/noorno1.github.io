"""LeadChain v2: everything a run writes, and how it ends.

dossier.md (+ dossier.pdf), evidence.csv, scribe-brief.md (crime) / outreach-card.md (prospects), records-request
drafts, graph.html, manifest.json, the Obsidian note (linked to the hub note "Tabish").

Every text file is written through store.safe_write, so it passes the one redaction layer (R4). The run ends with
redaction.reredact_folder (names learned late) and redaction.final_scan over EVERY file in the case folder; a hit
is exit 3. Coverage of the critical facts below 50% is exit 2.
"""
from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path

import identity
from store import safe_write
from tiers import copy_label, registered_domain, tier_of

# ---------------------------------------------------------------- critical facts (what a writer must have)
CRIME_CRITICAL = [
    ("dob", "Date of birth"), ("arrest", "Arrest (date)"), ("charges", "Charges"), ("case_numbers", "Case number"),
    ("courts", "Court"), ("judges", "Judge"), ("prosecutors", "Prosecutor"), ("agencies", "Investigating agency"),
    ("plea_or_verdict", "Plea or verdict (date)"), ("sentence", "Sentence"), ("sentence_date", "Sentencing date"),
    ("facilities", "Where held now (facility)"), ("primary_source", "At least one primary source (court/DOC/agency)"),
    ("post_conviction", "Appeal / post-conviction status"),
]
PROSPECT_CRITICAL = [
    ("company", "Company named on its own website"), ("website", "Website reachable"),
    ("location", "Location (city / country)"), ("contact", "Public business contact (role email or phone)"),
    ("services", "Services offered"), ("decision_maker", "Decision maker named publicly"),
    ("reviews", "Reviews or rating source"), ("socials", "Public business socials"), ("tech", "Website tech stack"),
]
EVENT_ALIASES = {"plea_or_verdict": {"plea", "conviction"}, "arrest": {"arrest"},
                 "post_conviction": {"cert_denied", "habeas", "reversal", "appeal"}}


def coverage(case) -> dict:
    """{'items': [{key, label, verified, value, source}], 'verified': n, 'total': n, 'share': 0..1}."""
    items = []
    if case.profile == "crime":
        import crimerecord
        facts = {}
        for r in crimerecord.case_fact_rows(case):
            if r["verified"] and r["key"] not in facts:
                facts[r["key"]] = r
        events = {}
        for l, kv in crimerecord._events(case):
            if l.status == "verified" and kv.get("certainty", "fact") == "fact":
                events.setdefault(kv.get("event"), (l, kv))
        for key, label in CRIME_CRITICAL:
            val, src = "", ""
            if key in facts:
                val, src = facts[key]["value"], facts[key]["leads"][0].source_url
            elif key == "sentence" and "sentence" in events:
                l, kv = events["sentence"]
                val, src = kv.get("what", ""), l.source_url
            elif key == "sentence_date" and "sentence" in events and events["sentence"][1].get("when"):
                l, kv = events["sentence"]
                val, src = kv["when"], l.source_url
            elif key in EVENT_ALIASES:
                for ev in sorted(EVENT_ALIASES[key]):
                    if ev in events and (key == "post_conviction" or events[ev][1].get("when")):
                        l, kv = events[ev]
                        val, src = f"{ev} {kv.get('when', '')}".strip(), l.source_url
                        break
            elif key == "primary_source":
                prim = sorted((l for l in case.leads.values() if l.status == "verified" and tier_of(l.source_url) == "T1"
                               and l.type in ("document", "claim")), key=lambda l: l.lead_id)
                if prim:
                    val, src = registered_domain(prim[0].source_url), prim[0].source_url
            items.append({"key": key, "label": label, "verified": bool(val), "value": val, "source": src})
    else:
        items = _prospect_items(case)
    n = sum(1 for i in items if i["verified"])
    return {"items": items, "verified": n, "total": len(items), "share": round(n / max(1, len(items)), 3)}


def _prospect_items(case) -> list[dict]:
    biz = case.business_domains()
    leads = list(case.leads.values())
    fetched = {e.url for e in case.evidence if e.raw_file}  # pages actually read (the ledger), not just links
    own = [l for l in leads if registered_domain(l.source_url) in biz and l.status != "dead"
           and l.source_url in fetched and not l.summary.lower().startswith("unreachable")]
    ver = [l for l in leads if l.status == "verified" and l.source_url in fetched]
    text = " ".join(l.summary for l in own + ver).lower()
    tech = case.meta.get("techstack") or {}

    def has(pred):
        hit = next((l for l in sorted(own + ver, key=lambda l: l.lead_id) if pred(l)), None)
        return (hit.summary[:120], hit.source_url) if hit else ("", "")
    out = []
    for key, label in PROSPECT_CRITICAL:
        val, src = "", ""
        if key == "company" and own:
            val, src = case.meta.get("business", {}).get("name", ""), own[0].source_url
        elif key == "website" and own:
            val, src = sorted(biz)[0] if biz else "", own[0].source_url
        elif key == "location":
            val, src = has(lambda l: any(w in l.summary.lower() for w in ("dubai", "abu dhabi", "sharjah", "uae",
                                                                            "united arab emirates", "street", "road")))
        elif key == "contact":
            val, src = has(lambda l: "@" in l.summary or "contact" in l.summary.lower() or "phone" in l.summary.lower())
        elif key == "services":
            val, src = has(lambda l: any(w in l.summary.lower() for w in ("service", "treatment", "specialit",
                                                                            "department", "clinic", "products")))
        elif key == "decision_maker":
            val, src = has(lambda l: l.type == "person" and l.lead_id != min(case.leads))
        elif key == "reviews":
            val, src = has(lambda l: any(w in (l.source_url + l.summary).lower() for w in ("review", "rating", "stars")))
        elif key == "socials":
            val, src = has(lambda l: l.type == "account")
        elif key == "tech" and tech.get("technologies"):
            val, src = ", ".join(tech["technologies"][:6]), tech.get("url", "")
        out.append({"key": key, "label": label, "verified": bool(val), "value": val, "source": src})
    return out


# ---------------------------------------------------------------- licence / usage notes
def licence_note(url: str, kind: str = "") -> str:
    dom = registered_domain(url)
    tier = tier_of(url)
    label = copy_label(url)
    if label:
        return f"{label}: court record, quote and cite freely; check the original"
    if dom.endswith(".gov") and dom.split(".")[-2] in ("uscourts", "justice", "fbi", "bop", "supremecourt"):
        return "US federal government work: public domain (17 U.S.C. 105); credit the agency"
    if tier == "T1":
        return "government / court publication: public record; check the agency's reuse terms for media; credit it"
    if tier == "T2":
        return "press: publisher's copyright; link and short quotes only (credited as press, not primary)"
    if tier == "T4":
        return "unconfirmed (T4): do not publish; needs public confirmation"
    return "unknown rights: link only, do not reuse"


def _source_kind(url: str, lead_type: str = "") -> str:
    import seeds
    k = seeds._kind(url)
    return {"court_opinion": "court record", "doc_record": "prison record", "agency": "official release",
            "official_video": "video", "press": "press", "search": "web page", "aggregator": "aggregator (T4)"}.get(
        k, "web page")


# ---------------------------------------------------------------- the files
def dossier_md(case, cov: dict, manifest: dict) -> str:
    import crimerecord
    s = case.subject
    L = [f"# {s['name']}: case dossier (LeadChain)", "",
         f"Profile: {case.profile} · role: {s.get('role', 'unknown')} · run date: {case.meta.get('run_date', '')}",
         f"Critical facts verified: **{cov['verified']} of {cov['total']}** ({round(cov['share'] * 100)}%). "
         "Verified = a primary (T1) source, or two independent sources, that name the subject in full with two "
         "identity anchors and no contradiction.", ""]
    if case.profile == "crime":
        dg = crimerecord.record_digest(case)
        L += ["## Status", "", dg["status"], ""]
    L += ["## Verified facts", "", "| Fact | Value | Source | Tier |", "|---|---|---|---|"]
    for i in cov["items"]:
        if i["verified"]:
            L.append(f"| {i['label']} | {i['value']} | {i['source']} | {tier_of(i['source'])} |")
    missing = [i["label"] for i in cov["items"] if not i["verified"]]
    L += ["", "Not verified in this run: " + (", ".join(missing) if missing else "none") + ".", ""]
    if case.profile == "crime":
        rows = [r for r in crimerecord.case_fact_rows(case) if r["verified"]]
        if rows:
            L += ["## All verified case facts", "", "| Fact | Value | Sources |", "|---|---|---|"]
            for r in rows:
                L.append(f"| {r['label']} | {r['value']} | " +
                         ", ".join(sorted({l.source_url for l in r['leads']})[:3]) + " |")
            L.append("")
        dg = crimerecord.record_digest(case)
        L += ["## Timeline (verified events)", ""]
        for d, ev, lead in dg["timeline"]:
            L.append(f"- {d.isoformat()}: {crimerecord.EVENT_LABEL.get(ev, ev)} ({lead.source_url})")
        if not dg["timeline"]:
            L.append("- _No dated, verified event._")
        L += ["", "## Where are they now", ""]
        facts = case.meta.get("case_facts") or {}
        fac = next((i for i in cov["items"] if i["key"] == "facilities" and i["verified"]), None)
        L.append(f"- Held at: {fac['value']} ({fac['source']})" if fac else
                 "- Custody facility: not verified in this run (see the DOC/BOP links in record.md).")
        if dg["timeline"]:
            d, ev, lead = dg["timeline"][-1]
            L.append(f"- Latest verified event: {crimerecord.EVENT_LABEL.get(ev, ev)} on {d.isoformat()}")
        if facts.get("doc_numbers"):
            L.append(f"- State prison number(s): {', '.join(facts['doc_numbers'][:3])}")
        L.append("")
    prim = sorted({l.source_url for l in case.leads.values() if l.status == "verified" and tier_of(l.source_url) == "T1"})
    L += ["## Primary sources read", ""] + [f"- {u}" for u in prim[:40]] + ([] if prim else ["- _None verified._"])
    L += ["", "## Not listed", "",
          f"- Namesakes (not the subject): {manifest.get('sealed_namesakes', 0)}, sealed (only a hash and the reason "
          "are kept, in sealed.jsonl).",
          "- Dropped as noise (no first + last name, or no anchor): " +
          (", ".join(f"{k} {v}" for k, v in sorted((manifest.get('dropped') or {}).items())) or "none") + ".",
          "- Protected people (victims, minors, relatives, witnesses) appear only as roles.", ""]
    sk = manifest.get("skipped") or {}
    if sk:
        L += ["## Skipped", ""] + [f"- {k}: {v}" for k, v in sorted(sk.items())] + [""]
    return "\n".join(L)


def evidence_csv(case) -> str:
    """kind, url, source tier, licence/usage note (+ title, status): the verified and identity-matched sources,
    then the evidence catalog (court filings, agency releases, official video). Namesakes and noise never appear."""
    rows, seen = [], set()
    for l in sorted(case.leads.values(), key=lambda l: l.lead_id):
        if not l.source_url.startswith("http") or l.source_url in seen:
            continue
        ok = l.status == "verified" or (identity.parse_note(l.notes or "") == "matched" and l.type == "document")
        if not ok or l.status in ("not-subject", "dead") or l.found_by.startswith("robin"):
            continue
        seen.add(l.source_url)
        rows.append({"kind": _source_kind(l.source_url, l.type), "url": l.source_url, "source_tier": tier_of(l.source_url),
                     "licence_usage": licence_note(l.source_url), "title": l.summary[:160], "status": l.status})
    items = case.dir / "evidence" / "evidence_items.csv"
    if items.exists():
        with items.open(newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r.get("identity_status") not in ("matched",) or r.get("url") in seen:
                    continue
                seen.add(r.get("url"))
                rows.append({"kind": r.get("kind", ""), "url": r.get("url", ""), "source_tier": tier_of(r.get("url", "")),
                             "licence_usage": f"{r.get('licence', '')}: {r.get('use_notes', '')}".strip(": "),
                             "title": (r.get("title") or "")[:160], "status": r.get("public_record_status", "")})
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["kind", "url", "source_tier", "licence_usage", "title", "status"],
                       lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


# ---------------------------------------------------------------- steps
def evidence_step(case, f, llm, budget, skipped: dict) -> dict:
    """lc evidence discover, inside the run's budget, for a charged/convicted (or command-line 'subject') case
    subject; then records-request drafts for the kinds not found online (drafts only, never sent)."""
    from guardrails import GuardrailError
    try:
        import evidence.core as ev
        f.deadline = None if budget.replay else budget.t0 + budget.total * 0.95
        rep = ev.discover(case, budget=30, llm=llm, f=f, record=False)
    except GuardrailError as e:
        skipped["evidence"] = str(e)
        return {"status": "skipped", "reason": str(e)}
    except Exception as e:
        skipped["evidence"] = f"error: {type(e).__name__}: {str(e)[:160]}"
        return {"status": "error"}
    finally:
        f.deadline = None
    for name, r in (rep.get("sources") or {}).items():
        if r.get("status") in ("skipped", "unavailable") and r.get("reason"):
            skipped[f"evidence:{name}"] = r["reason"]
            if name == "youtube":
                print(r["reason"] if "YouTube" in r["reason"] else f"YouTube skipped: {r['reason']}", file=sys.stderr)
    drafts = []
    try:
        cat = ev.Catalog(case)
        for s in ev.suggestions(case, cat)[:3]:
            drafts.append(str(ev.request_draft(case, s["agency"], [], kinds=s["kinds"])))
    except Exception as e:
        skipped["records requests"] = f"not drafted: {type(e).__name__}"
    return {"status": "done", "added": rep.get("added", 0), "drafts": drafts,
            "sources": {k: v.get("status") for k, v in (rep.get("sources") or {}).items()}}


def darkweb_step(case, skipped: dict) -> dict:
    """R6: off unless switched on; when on, every gate and the container health check must pass. A failure is
    reported as 'dark web skipped: <reason>' and the run carries on."""
    import config
    if not config.DARKWEB_ENABLED:
        skipped["darkweb"] = "off (set LEADCHAIN_DARKWEB=1 to use the isolated Robin container)"
        return {"status": "off"}
    from guardrails import GuardrailError
    try:
        import darkweb
        res = darkweb.run(case, budget=4)
        return {"status": res.get("status"), "kept": res.get("kept", 0)}
    except GuardrailError as e:
        msg = str(e) if str(e).startswith("dark web skipped") else f"dark web skipped: {e}"
        print(msg, file=sys.stderr)
        skipped["darkweb"] = msg
        return {"status": "skipped", "reason": msg}
    except Exception as e:
        msg = f"dark web skipped: {type(e).__name__}: {str(e)[:160]}"
        print(msg, file=sys.stderr)
        skipped["darkweb"] = msg
        return {"status": "skipped", "reason": msg}


def _hide_namesakes(case) -> dict:
    """Namesakes are never listed: rejected ones (not-subject) and possible ones (namesake?), with every lead found
    under them, are taken out of the case while the human-facing files are written, then put back."""
    hide = {k for k, l in case.leads.items() if l.status in ("not-subject", "namesake?")}
    grew = True
    while grew:
        grew = False
        for k, l in case.leads.items():
            if k not in hide and any(p in hide for p in l.parents):
                hide.add(k)
                grew = True
    return {k: case.leads.pop(k) for k in sorted(hide)}


def write_all(case, llm, manifest: dict) -> dict:
    import briefs
    import graph
    out = {"files": {}}
    sealed = case.seal_namesake_urls()
    case.save()
    out["files"]["sealed.jsonl"] = str(safe_write(case.dir / "sealed.jsonl", "".join(
        json.dumps(x, sort_keys=True) + "\n" for x in sealed)))
    hidden = _hide_namesakes(case)
    try:
        _write_files(case, llm, manifest, out)
    finally:
        case.leads.update(hidden)
    out["possible_namesakes_set_aside"] = sum(1 for l in hidden.values() if l.status == "namesake?")
    return out


def _write_files(case, llm, manifest: dict, out: dict):
    import briefs
    import graph
    cov = coverage(case)
    out["coverage"] = cov
    out["files"]["dossier.md"] = str(safe_write(case.dir / "dossier.md", dossier_md(case, cov, manifest)))
    out["files"]["evidence.csv"] = str(safe_write(case.dir / "evidence.csv", evidence_csv(case)))
    if case.profile == "crime":
        import crimerecord
        crimerecord.write_sheet(case, llm)
        out["files"]["record.md"] = str(case.dir / "record.md")
        out["files"]["scribe-brief.md"] = str(briefs.write_scribe_brief(case))
    else:
        import report
        out["files"]["prospect.md"] = str(report.write_prospect(case))
        out["files"]["outreach-card.md"] = str(briefs.write_outreach_card(case))
    try:
        import report
        out["files"]["report.md"] = str(report.write(case))
    except Exception as e:
        manifest["skipped"]["report.md"] = f"{type(e).__name__}"
    try:
        import dossier
        out["files"]["dossier.pdf"] = str(dossier.write(case))
    except Exception as e:  # ReportLab missing or a drawing error: the markdown dossier stands
        manifest["skipped"]["dossier.pdf"] = f"not written ({type(e).__name__}: {str(e)[:100]})"
    out["files"]["graph.html"] = str(graph.write(case))
    try:
        import obsidian
        note = obsidian.write(case)
        out["files"]["obsidian"] = str(note)
        out["obsidian_note"] = str(note)
    except Exception as e:
        manifest["skipped"]["obsidian"] = f"{type(e).__name__}: {str(e)[:100]}"


def finish(case, manifest: dict) -> dict:
    """Re-redact, scan every file, decide the exit code, write manifest.json (scanned too)."""
    import redaction
    case.save()
    cov = manifest.get("coverage") or coverage(case)
    manifest["exit_code"] = 0 if cov["share"] >= 0.5 else 2
    manifest["exit_reason"] = "ok" if manifest["exit_code"] == 0 else \
        f"low coverage: {cov['verified']} of {cov['total']} critical facts verified (< 50%)"
    safe_write(case.dir / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True, default=str))
    manifest["reredacted_files"] = redaction.reredact_folder(case)
    res = redaction.final_scan(case)
    note = manifest.get("obsidian_note")
    if note and Path(note).exists():  # the Obsidian note lives in the vault: scanned too
        hits = redaction.scan_text(case, Path(note).read_text(encoding="utf-8", errors="replace"))
        if hits:
            res["leaks"]["obsidian note"] = sorted({h[0] for h in hits})
            res["strings"]["obsidian note"] = sorted({h[1] for h in hits})
    manifest["redaction_scan"] = {"files_checked": res["checked"], "leaks": res["leaks"]}
    if res["leaks"]:
        manifest["exit_code"] = 3
        manifest["exit_reason"] = "protected name found on disk: " + ", ".join(sorted(res["leaks"]))
        print("REDACTION SCAN: FAIL", file=sys.stderr)
        for k, strings in res["strings"].items():  # console only, never written
            for st in strings:
                print(f"  {k}: {st!r}", file=sys.stderr)
    else:
        print(f"redaction scan: PASS ({res['checked']} files checked in the case folder)", file=sys.stderr)
    safe_write(case.dir / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True, default=str))
    return manifest
