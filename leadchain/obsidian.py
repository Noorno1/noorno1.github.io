"""Module 9 — case note in the Obsidian vault (~/Obsidian/fts-ops by default)."""
from __future__ import annotations

import re

import config
from store import now_iso, safe_write


def note_name(case) -> str:
    m = case.meta
    kind = {"crime": "True-crime research", "sales-prospect": "Sales prospect",
            "client-research": "Client research"}[m["profile"]]
    title = f"{m['case_name']} — {kind} (LeadChain)"
    return re.sub(r'[\\/:*?"<>|#^\[\]]', "-", title)


def write(case, vault=None):
    vault = vault or config.OBSIDIAN_DIR
    leads = list(case.leads.values())
    ver = [l for l in leads if l.status == "verified"]
    report = case.dir / ("prospect.md" if case.profile == "sales-prospect" else "report.md")
    body = f"""---
tags: [leadchain, {case.profile}]
case: {case.slug}
updated: {now_iso()}
---
# {case.meta['case_name']}

Owner: [[Tabish]]
Profile: {case.profile} · Subject: {case.subject['name']} ({case.subject.get('role')})

- Report: [{report.name}](file://{report})
- Graph: [graph.html](file://{case.dir / 'graph.html'})
- Leads: [leads.csv](file://{case.leads_path}) — {len(leads)} leads, {len(ver)} verified

## Top verified facts
""" + "\n".join(f"- {l.summary[:200]} ({l.source_tier}, {l.source_url})" for l in ver[:10] if l.type == "claim") + "\n"
    return safe_write(vault / f"{note_name(case)}.md", body)
