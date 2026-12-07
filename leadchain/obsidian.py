"""Module 9 — case note in the Obsidian vault.

Vault: config [paths] obsidian_dir / LEADCHAIN_OBSIDIAN / --vault (default ~/Obsidian/fts-ops).
Every case note links to the hub note (config [obsidian] hub / LEADCHAIN_OBSIDIAN_HUB, default
"Tabish"), and the hub note lists every case note once. The hub note is created if missing;
an existing one is backed up before a line is appended, and never otherwise changed.
"""
from __future__ import annotations

import re

import config
from report import is_fact
from guardrails import check_path
from store import backup, now_iso, safe_append, safe_write


def note_name(case) -> str:
    m = case.meta
    kind = {"crime": "True-crime research", "sales-prospect": "Sales prospect",
            "client-research": "Client research"}[m["profile"]]
    title = f"{m['case_name']} — {kind} (LeadChain)"
    return re.sub(r'[\\/:*?"<>|#^\[\]]', "-", title)


def link_hub(vault, hub: str, note: str) -> None:
    """Make sure the hub note lists [[note]] (append only, after a backup)."""
    path = check_path(vault / f"{hub}.md", write=True)
    line = f"- [[{note}]]"
    if not path.exists():
        safe_write(path, f"# {hub}\n\n## LeadChain cases\n\n{line}\n")
        return
    if f"[[{note}]]" in path.read_text(encoding="utf-8", errors="replace"):
        return
    backup(path)
    safe_append(path, line)


def write(case, vault=None, hub: str | None = None):
    from pathlib import Path
    vault = Path(vault).expanduser() if vault else config.OBSIDIAN_DIR
    hub = hub or config.OBSIDIAN_HUB
    leads = list(case.leads.values())
    ver = [l for l in leads if l.status == "verified"]
    report = case.dir / ("prospect.md" if case.profile == "sales-prospect" else "report.md")
    body = f"""---
tags: [leadchain, {case.profile}]
case: {case.slug}
updated: {now_iso()}
---
# {case.meta['case_name']}

Hub: [[{hub}]]
Profile: {case.profile} · Subject: {case.subject['name']} ({case.subject.get('role')})

- Report: [{report.name}](file://{report})
- Case file (PDF): [dossier.pdf](file://{case.dir / 'dossier.pdf'})
- Graph: [graph.html](file://{case.dir / 'graph.html'})
- Record sheet: [record.md](file://{case.dir / 'record.md'}) (if a record lookup was run)
- Leads: [leads.csv](file://{case.leads_path}) — {len(leads)} leads, {len(ver)} verified, {sum(1 for l in leads if l.status == "namesake?")} possible namesakes set aside

## Top verified facts
""" + "\n".join([f"- {l.summary[:200]} ({l.source_tier}, {l.source_url})" for l in ver[:40] if l.type == "claim" and is_fact(l)][:10]) + "\n"
    path = safe_write(check_path(vault / f"{note_name(case)}.md", write=True), case.redact_output(body))
    link_hub(vault, hub, note_name(case))
    return path
