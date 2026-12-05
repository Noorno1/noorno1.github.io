"""seed-pack: import the sources of a crime research pack as leads.

A pack is a folder of markdown (.md, .markdown, .txt) and CSV files listing sources:
  * markdown: [title](https://...) links and bare https:// URLs (the line gives the title);
  * CSV: a column named url / link / source_url / source / href, and optionally
    title / summary / name / headline and notes / note / description.
Each URL becomes an open lead (document for T1 court/government sources, mention otherwise)
under a "Seed pack" lead, found_by="seed-pack". Nothing is fetched here: `expand` fetches
them (robots.txt, rate limits, request log), and they pass the identity gate like any
automated hit. Blocked sources (paid people-search, breach data, logins, .onion) are refused
by guardrails.check_url and listed as skipped. The pack folder is only read.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from guardrails import GuardrailError, check_path, check_url
from tiers import tier_of

MD_LINK = re.compile(r"\[([^\]]{1,300})\]\((https?://[^\s)]+)\)")
BARE_URL = re.compile(r"(?<![(\[<])\bhttps?://[^\s<>\"')\]]+")
URL_COLS = ("url", "link", "source_url", "source", "href")
TITLE_COLS = ("title", "summary", "name", "headline")
NOTE_COLS = ("notes", "note", "description", "comment")


def _clean_url(u: str) -> str:
    return u.rstrip(".,;:!?*_")


def from_markdown(text: str) -> list[dict]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        seen = set()
        for title, url in MD_LINK.findall(line):
            url = _clean_url(url)
            seen.add(url)
            out.append({"url": url, "title": title.strip(), "line": n})
        for url in BARE_URL.findall(line):
            url = _clean_url(url)
            if url in seen:
                continue
            title = re.sub(r"[#>*`_-]+", " ", BARE_URL.sub("", line)).strip(" :–—|")
            out.append({"url": url, "title": title or url, "line": n})
    return out


def from_csv(text: str) -> list[dict]:
    rows = list(csv.DictReader(text.splitlines()))
    if not rows:
        return []
    cols = {c.lower().strip(): c for c in rows[0].keys() if c}
    ucol = next((cols[c] for c in URL_COLS if c in cols), None)
    if not ucol:
        return []
    tcol = next((cols[c] for c in TITLE_COLS if c in cols), None)
    ncol = next((cols[c] for c in NOTE_COLS if c in cols), None)
    out = []
    for n, r in enumerate(rows, 2):
        url = _clean_url((r.get(ucol) or "").strip())
        if url.startswith("http"):
            out.append({"url": url, "title": (r.get(tcol) or "").strip() if tcol else "",
                        "notes": (r.get(ncol) or "").strip() if ncol else "", "line": n})
    return out


def read_pack(pack: Path) -> list[dict]:
    pack = check_path(Path(pack).expanduser())
    if not pack.is_dir():
        raise FileNotFoundError(f"case pack folder not found: {pack}")
    items = []
    for p in sorted(pack.rglob("*")):
        if not p.is_file() or any(part.startswith(".") for part in p.relative_to(pack).parts):
            continue
        ext = p.suffix.lower()
        if ext not in (".md", ".markdown", ".txt", ".csv"):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        for it in (from_csv(text) if ext == ".csv" else from_markdown(text)):
            items.append({**it, "file": str(p.relative_to(pack))})
    return items


def run(case, pack: Path, parent_id: str | None = None) -> dict:
    items = read_pack(pack)
    root = parent_id or min(case.leads)
    hub = case.add_lead("document", f"Seed pack: {Path(pack).expanduser().name}", [root], found_by="seed-pack:root",
                        confidence=0.9, notes=f"imported from {Path(pack).expanduser()}")
    added, skipped, dupes = [], [], 0
    for it in items:
        try:
            check_url(it["url"])
        except GuardrailError as e:
            skipped.append(f"{it['url']} ({e})")
            continue
        if case.find(source_url=it["url"]):
            dupes += 1
            continue
        t = "document" if tier_of(it["url"]) == "T1" else "mention"
        note = f"from {it['file']} line {it['line']}" + (f"; {it['notes']}" if it.get("notes") else "")
        added.append(case.add_lead(t, it["title"] or it["url"], [hub.lead_id], source_url=it["url"],
                                   found_by="seed-pack", confidence=0.5, notes=note))
    if skipped:
        hub.notes += f" | refused by guardrails: {len(skipped)}"
    return {"pack": str(pack), "found": len(items), "added": len(added), "duplicates": dupes,
            "refused": skipped, "seed_lead": hub.lead_id,
            "by_tier": {t: sum(1 for l in added if l.source_tier == t) for t in ("T1", "T2", "T3", "T4")}}
