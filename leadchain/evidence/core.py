"""lc evidence: discover, list, fetch, pack, request-draft, and EVIDENCE.md.

Nothing downloads during discover. `fetch` downloads an item only when guard.may_fetch allows it. `request-draft`
writes a draft file and stops: this package contains no code that sends mail or posts to any server.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import date
from pathlib import Path

import identity
from store import now_iso, safe_write, slugify

from . import guard
from .agency import Agency, seeds
from .archive import InternetArchive
from .courtlistener import CourtListener
from .model import KINDS, MONETIZATION, Catalog
from .muckrock import MuckRock
from .mugshot import Mugshot
from .press import Press
from .statecourt import StateCourt
from .youtube import YouTube

ADAPTERS = {"courtlistener": CourtListener, "statecourt": StateCourt, "agency": Agency, "mugshot": Mugshot,
            "youtube": YouTube, "archive": InternetArchive, "muckrock": MuckRock, "press": Press}
ORDER = ["statecourt", "agency", "mugshot", "courtlistener", "youtube", "archive", "muckrock", "press"]
# share of the request budget per source (at least 2 each)
SHARE = {"statecourt": 0.1, "agency": 0.35, "mugshot": 0.1, "courtlistener": 0.08, "youtube": 0.15, "archive": 0.15,
         "muckrock": 0.07, "press": 0.0}  # press reads the case's own stored pages: no requests
LEGAL = {"CO": "the Colorado Criminal Justice Records Act (C.R.S. 24-72-301 to -309) and, for records that are not "
               "criminal justice records, the Colorado Open Records Act (C.R.S. 24-72-201 et seq.)",
         "FL": "Florida's public records law (Chapter 119, Florida Statutes)",
         "ID": "the Idaho Public Records Act (Idaho Code 74-101 et seq.)",
         "WI": "the Wisconsin public records law (Wis. Stat. 19.31-19.39)",
         "federal": "the Freedom of Information Act (5 U.S.C. 552)"}
KIND_LABEL = {"mugshot": "Booking photos and offender records", "bodycam": "Body-camera footage",
              "dashcam": "Dash-camera footage", "audio911": "911 audio", "interrogation": "Interrogation / interview "
              "recordings", "confession": "Confession recordings", "statement": "Statements (as released or read "
              "into the record)", "filing": "Court filings", "affidavit": "Affidavits and warrants",
              "autopsy": "Autopsy and coroner reports", "press": "Press releases and agency pages",
              "docket": "Court dockets", "hearing": "Court hearings"}
REQUESTABLE = ("bodycam", "dashcam", "audio911", "interrogation", "affidavit", "filing")


HTTP_DIR = ("evidence", "http")  # recorded answers of the last discover run (for replay and saved fixtures)
TEXT_TYPES = ("json", "html", "xml", "text", "javascript")


def _record(case, f):
    """Wrap the Fetcher so every answer of this run is kept in evidence/http/ (text answers only, redacted, no
    request headers: tokens and keys travel in headers and are never stored). Binary files keep only status/size."""
    d = case.dir.joinpath(*HTTP_DIR)
    d.mkdir(parents=True, exist_ok=True)
    idx_path = d / "index.json"
    index = json.loads(idx_path.read_text()) if idx_path.exists() else {}
    raw_get = f._raw_get

    def recording(url, headers=None, timeout=None):
        st, ctype, body, final = raw_get(url, headers=headers, timeout=timeout)
        key = hashlib.sha256(url.encode()).hexdigest()[:24]
        text = any(t in (ctype or "").lower() for t in TEXT_TYPES)
        if text:
            safe_write(d / f"{key}.body", guard.scrub_secrets(body.decode("utf-8", errors="replace")))
        index[url] = {"status": st, "content_type": ctype, "final_url": final, "file": f"{key}.body" if text else "",
                      "size": len(body or b"")}
        safe_write(idx_path, guard.scrub_secrets(json.dumps(index, indent=1)))
        return st, ctype, body, final
    f._raw_get = recording
    return d


def _rerecord(case) -> None:
    """Redact the recorded answers again with the final redact list (names found later in the run)."""
    d = case.dir.joinpath(*HTTP_DIR)
    for p in d.glob("*.body"):
        safe_write(p, p.read_text(encoding="utf-8"))


def replay_get(http_dir: Path):
    """A _raw_get that answers only from recorded answers (offline replay, saved fixtures); 404 otherwise."""
    index = json.loads((http_dir / "index.json").read_text())

    def get(url, headers=None, timeout=None):
        e = index.get(url)
        if not e:
            return 404, "text/html", b"", url
        body = (http_dir / e["file"]).read_bytes() if e.get("file") else b""
        return e["status"], e["content_type"], body, e.get("final_url") or url
    return get


def discover(case, sources: list[str] | None = None, budget: int = 40, llm=None, f=None, record: bool = True) -> dict:
    guard.check_subject(case)
    from net import Fetcher
    f = f or Fetcher(case)
    if record:
        _record(case, f)
    names = [s for s in (sources or ORDER) if s in ADAPTERS]
    unknown = [s for s in (sources or []) if s not in ADAPTERS and s != "all"]
    if unknown:
        raise ValueError(f"unknown evidence source(s): {', '.join(unknown)} (choose from {', '.join(ORDER)})")
    names = [s for s in ORDER if s in names]
    cat = Catalog(case)
    report = {"run_at": now_iso(), "budget": budget, "sources": {}, "manual": [], "added": 0, "noise": {}}
    for name in names:
        share = max(2, int(round(budget * SHARE[name] / max(sum(SHARE[n] for n in names), 0.01))))
        res = ADAPTERS[name](case, f, llm, budget=share).run()
        before = len(cat.items)
        for it in res.items:
            cat.add(it)
        report["added"] += len(cat.items) - before
        report["sources"][name] = {"status": res.status, "items": len(res.items), "reason": guard.scrub_secrets(res.reason),
                                   "requests": res.requests, "summary": guard.scrub_secrets(res.summary()),
                                   "noise": res.noise}
        if res.noise:
            report.setdefault("noise", {})[name] = res.noise
        report["manual"] += [guard.scrub_secrets(m) for m in res.manual]
    link_rehosts(cat)
    case.meta["evidence"] = report
    cat.save()
    case.save()
    if record:
        _rerecord(case)
    write_markdown(case, cat)
    return report


def link_rehosts(cat: Catalog) -> int:
    """Retest 5, G1: a press re-host (a newsroom page carrying the released files) points at the primary release it
    copies: the identity-matched official release page (agency or court) of the case, earliest first."""
    primaries = sorted((i for i in cat.items.values() if i.identity_status == "matched" and i.source_type in
                        ("agency", "statecourt") and i.kind in ("press", "filing", "docket")),
                       key=lambda i: (i.source_type != "agency", i.date_published or "9999", i.item_id))
    n = 0
    for i in cat.items.values():
        if i.source_type != "press" or i.parent_id:
            continue
        if primaries:
            i.parent_id = primaries[0].item_id
            n += 1
        elif "primary release not in the catalog" not in i.notes:
            i.notes = (i.notes + "; " if i.notes else "") + "primary release not in the catalog: check by hand"
    return n


def counts(case) -> dict:
    """{'kind/identity': n} plus per-item keys, for replay parity."""
    out: dict = {}
    for i in Catalog(case).items.values():
        out[f"{i.kind}/{i.identity_status}"] = out.get(f"{i.kind}/{i.identity_status}", 0) + 1
    return out


def replay(case, base: Path) -> tuple[object, dict, dict]:
    """Run discover again from the recorded answers of the live run, in a copy of the case under base (the live
    case is not touched). Returns (replayed case, live counts, replayed counts)."""
    from unittest import mock

    import config
    from net import Fetcher
    from store import Case
    src = case.dir.joinpath(*HTTP_DIR)
    if not (src / "index.json").exists():
        raise FileNotFoundError(f"no recorded answers in {src}: run ./lc evidence discover {case.slug} first")
    dest = Path(base) / case.slug
    shutil.copytree(case.dir, dest, ignore=shutil.ignore_patterns("evidence-pack", "raw", "*.bak-*"))
    for n in ("evidence_items.csv", "manifest.json", "EVIDENCE.md"):
        (dest / n).unlink(missing_ok=True)
    shutil.rmtree(dest / "evidence" / "cache", ignore_errors=True)
    used = {n for n, v in ((case.meta.get("evidence") or {}).get("sources") or {}).items() if v.get("status") != "skipped"}
    keys = {"COURTLISTENER_TOKEN": "courtlistener" in used, "YOUTUBE_API_KEY": "youtube" in used}
    real_secret = config.secret

    def secret(name):  # replay answers never need a real key: the recorded answers ignore headers
        return "replay-placeholder" if keys.get(name) else (None if name in keys else real_secret(name))
    with mock.patch.object(config, "CASES_DIR", Path(base)), mock.patch.object(config, "secret", secret):
        rc = Case(case.slug)
        rc.dir.joinpath("raw").mkdir(exist_ok=True)
        f = Fetcher(rc)
        f._raw_get = replay_get(dest.joinpath(*HTTP_DIR))
        f.robots_allows = lambda u: True
        f.sleep = lambda s: None
        prev = case.meta.get("evidence") or {}
        discover(rc, list(prev.get("sources") or ORDER), prev.get("budget") or 40, None, f, record=False)
    return rc, counts(case), counts(rc)


def list_items(case, kind: str = "", status: str = "") -> list:
    cat = Catalog(case)
    out = []
    for i in sorted(cat.items.values(), key=lambda x: x.item_id):
        if kind and i.kind != kind:
            continue
        if status and status not in (i.public_record_status, i.identity_status, i.licence) and \
                not (status == "fetched" and i.fetched):
            continue
        out.append(i)
    return out


def _download_urls(item) -> list[str]:
    """The file's address, then the court's archived copy (Internet Archive id_ link) when the live site is gone."""
    m = re.search(r"download=(https://archive\.org/download/\S+?)(?:;|$)", item.notes or "")
    if m:
        return [m.group(1)]
    out = [item.url]
    a = re.search(r"archived copy: (https://web\.archive\.org/web/\d+id_/\S+)", item.use_notes or "")
    if a:
        out.append(a.group(1))
    return out


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")[:80] or "file"


def fetch(case, item_ids: list[str], f=None) -> list[tuple[str, bool, str]]:
    """Download the given items where allowed. Returns (item_id, downloaded, reason). Never overwrites a file."""
    from net import Fetcher
    guard.check_subject(case)
    f = f or Fetcher(case)
    cat = Catalog(case)
    out = []
    raw = case.dir / "evidence" / "raw"
    for iid in item_ids:
        item = cat.items.get(iid)
        if item is None:
            out.append((iid, False, "no such item"))
            continue
        ok, why = guard.may_fetch(item)
        if not ok:
            out.append((iid, False, why))
            continue
        r, url, why = None, "", ""
        for url in _download_urls(item):
            try:
                guard.check_evidence_url(url)
                r = f.get(url, store=False, purpose=f"evidence fetch {iid}")
            except Exception as e:  # guardrail, robots.txt, rate limit, network
                r, why = None, f"{type(e).__name__}: {guard.scrub_secrets(str(e))}"
                continue
            if r.status < 400 and r.body:
                break
            why, r = f"HTTP {r.status}", None
        if r is None:
            out.append((iid, False, f"not downloaded: {why} (source unavailable, rerun later)"))
            continue
        sha = hashlib.sha256(r.body).hexdigest()
        raw.mkdir(parents=True, exist_ok=True)
        base = _safe(f"{iid}-{url.rsplit('/', 1)[-1]}")
        path = raw / base
        n = 1
        while path.exists():
            if hashlib.sha256(path.read_bytes()).hexdigest() == sha:
                break
            n += 1
            stem, dot, ext = base.rpartition(".")
            path = raw / (f"{stem}-v{n}.{ext}" if dot else f"{base}-v{n}")
        if not path.exists():
            path.write_bytes(r.body)
        item.sha256, item.size_bytes, item.fetched_at = sha, str(len(r.body)), now_iso()
        item.local_path = str(path.relative_to(case.dir))
        # the file is the public record as published: kept unaltered, but flagged if it names protected people
        import protect
        body_text = r.text or ""
        if body_text and protect.detect(body_text, case.subject_names(), []):
            item.redaction_needed = "True"
            if "names protected people" not in item.notes:
                item.notes = (item.notes + "; " if item.notes else "") + \
                    "file names protected people: keep private, redact before any publication"
        side = path.with_name(path.name + ".json")
        if not side.exists():
            safe_write(side, guard.scrub_secrets(json.dumps({**item.row(), "source_url": url, "final_url": r.url,
                                                             "content_type": r.content_type}, indent=2)))
        out.append((iid, True, f"downloaded to {item.local_path} (sha256 {sha[:16]})"))
    cat.save()
    write_markdown(case, cat)
    return out


def pack(case) -> Path:
    """cases/<slug>/evidence-pack/: the fetched files, manifest.json, evidence_items.csv and EVIDENCE.md."""
    cat = Catalog(case)
    cat.save()
    md = write_markdown(case, cat)
    dest = case.dir / "evidence-pack"
    (dest / "files").mkdir(parents=True, exist_ok=True)
    for i in cat.items.values():
        if not i.fetched or not (case.dir / i.local_path).exists():
            continue
        src = case.dir / i.local_path
        target = dest / "files" / src.name
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() != i.sha256:
            target = target.with_name(f"{target.stem}-{i.sha256[:8]}{target.suffix}")
        if not target.exists():
            shutil.copy2(src, target)
    for p in (cat.path, cat.manifest_path, md):
        shutil.copy2(p, dest / p.name)
    return dest


def legal_basis(state: str | None, agency: str = "") -> str:
    if re.search(r"(?i)\b(FBI|Federal|Department of Justice|U\.?S\.?)\b", agency):
        return LEGAL["federal"]
    return LEGAL.get(state or "", "the state's public records law")


def request_draft(case, agency: str, item_ids: list[str], fee_cap: int = 25, kinds: list[str] | None = None) -> Path:
    """Write drafts/<date>-<agency>.md: DRAFT, not sent. There is no send step in LeadChain."""
    guard.check_subject(case)
    cat = Catalog(case)
    items = [cat.items[i] for i in item_ids if i in cat.items]
    missing = [i for i in item_ids if i not in cat.items]
    ids = identity.subject_identifiers(case)
    st = ids.get("state")
    basis = legal_basis(st, agency)
    domain = next((r["domain"] for r in seeds(st, None) + seeds(ids.get("custody_state"), None)
                   if agency.lower() in r["agency"].lower() or r["agency"].lower() in agency.lower()), "")
    cases = ", ".join(ids.get("case_numbers", [])) or "(case number not known)"
    asks = [f"- {i.title} ({KIND_LABEL.get(i.kind, i.kind)}; {i.url}; item {i.item_id})" for i in items] or \
        [f"- {KIND_LABEL.get(k, k)} about this case" for k in (kinds or [])] or \
        ["- (describe the records: e.g. body-worn camera recordings, recorded interviews, 911 audio)"]
    name = case.subject["name"]
    body = [
        "DRAFT: not sent", "",
        "LeadChain wrote this draft. Nothing has been sent. Check every line, then send it yourself.", "",
        f"To: Records custodian, {agency}" + (f" (find the records request address on {domain})" if domain else ""),
        f"Subject: Public records request: {name}, case {cases}", "",
        f"Legal basis: {basis}.", "",
        "Dear Records Custodian,", "",
        f"Under {basis}, I request copies of the following records about {name} (case {cases}):", "", *asks, "",
        "Fee cap: please quote any fee before work starts. Do not do any work that costs more than "
        f"${fee_cap} without my written approval.", "",
        "I do not ask for the personal data of victims, minors, relatives or private witnesses; please redact it "
        "as the law requires. If any record is withheld, please cite the exemption and release the rest.", "",
        "Electronic copies are preferred.", "", "Thank you,", "[your name and contact details]", "",
        "---", f"Prepared {now_iso()} for case {case.slug}." + (f" Unknown item ids ignored: {', '.join(missing)}."
                                                               if missing else ""),
    ]
    d = case.dir / "drafts"
    d.mkdir(parents=True, exist_ok=True)
    stem = f"{date.today().isoformat()}-{slugify(case.redact_output(agency).replace('[', '').replace(']', ''))}"
    path = d / f"{stem}.md"
    n = 1
    while path.exists():
        n += 1
        path = d / f"{stem}-{n}.md"
    safe_write(path, guard.scrub_secrets(case.redact_output("\n".join(body) + "\n")))
    return path


def suggestions(case, cat: Catalog) -> list[dict]:
    """Records worth asking for: kinds the public sources did not yield, from the agencies of the case."""
    ids = identity.subject_identifiers(case)
    have = {i.kind for i in cat.items.values() if i.identity_status == "matched"}
    want = [k for k in REQUESTABLE if k not in have]
    if not want:
        return []
    from .agency import subject_counties
    out = []
    for r in seeds(ids.get("state"), subject_counties(case), ids.get("loc") or []):
        if r["kind"] in ("da", "police", "sheriff", "state-bureau") and r["state"] and "former site" not in r["agency"]:
            out.append({"agency": r["agency"], "kinds": want, "basis": legal_basis(ids.get("state"), r["agency"])})
    return out


def write_markdown(case, cat: Catalog | None = None) -> Path:
    cat = cat or Catalog(case)
    rep = case.meta.get("evidence") or {}
    red = case.redact_output
    name = case.subject["name"]
    items = sorted(cat.items.values(), key=lambda x: x.item_id)
    matched = [i for i in items if i.identity_status == "matched"]
    other = [i for i in items if i.identity_status != "matched"]
    L = [f"# Evidence catalog: {name}", "",
         f"Generated {now_iso()} by LeadChain (`lc evidence`). **{MONETIZATION}** Copyrighted third-party video "
         f"(Court TV, Law&Crime, news channels) is listed as a link only and never downloaded. Protected people "
         f"(victims, minors, relatives, witnesses) are redacted; nothing was searched about them.", ""]
    if rep.get("sources"):
        L += ["## Sources searched", ""]
        for n, s in rep["sources"].items():
            L.append(f"- {s['summary']}")
        yt = rep["sources"].get("youtube") or {}
        if yt.get("status") == "skipped" and "YOUTUBE_API_KEY" in (yt.get("reason") or ""):
            L.append("- **YouTube skipped: no key.** To search official channels, create a YouTube Data API v3 key "
                     "in Google Cloud (APIs & Services → Credentials → Create credentials → API key, restricted to "
                     "the YouTube Data API v3) and put it in `leadchain/.env` as `YOUTUBE_API_KEY=...` (the file stays "
                     "`chmod 600`; the key is never printed or logged).")
        noise = rep.get("noise") or {}
        if noise:
            L.append(f"- Not listed as noise (surname only, or no anchor of the case): {sum(noise.values())} result(s) "
                     f"(" + ", ".join(f"{k} {v}" for k, v in noise.items()) + ")")
        L.append("")
    counts = {k: sum(1 for i in matched if i.kind == k) for k in KINDS}
    L += ["## Counts (identity-matched items)", "", "| Kind | Items | Downloaded |", "|---|---|---|"]
    for k in KINDS:
        if counts[k]:
            L.append(f"| {KIND_LABEL.get(k, k)} | {counts[k]} | {sum(1 for i in matched if i.kind == k and i.fetched)} |")
    if not matched:
        L.append("| (none) | 0 | 0 |")
    L.append("")
    for k in KINDS:
        group = [i for i in matched if i.kind == k]
        if not group:
            continue
        L += [f"## {KIND_LABEL.get(k, k)}", ""]
        for i in group:
            ok, why = guard.may_fetch(i)
            dl = (f"downloaded: `{i.local_path}`, sha256 `{i.sha256[:16]}`" if i.fetched else
                  ("can be downloaded with `lc evidence fetch " + f"{case.slug} {i.item_id}`" if ok else why))
            L.append(f"- **{i.item_id}** {i.title} — {i.source_name}"
                     + (f", {i.agency_or_court}" if i.agency_or_court and i.agency_or_court != i.source_name else "")
                     + (f", case {i.case_number}" if i.case_number else "")
                     + f". Date: {i.date_event or i.date_published or 'not stated'}. Status: {i.public_record_status}; "
                       f"licence: {i.licence}. {i.use_notes}. <{i.url}> — {dl}."
                     + (" Names protected people: redacted here, never downloaded." if i.flag("protected_people_present")
                        else ""))
        L.append("")
    L += ["## Not this person, or not confirmed", "",
          "Items that fail the two-anchor identity rule: kept for the record, never counted or downloaded. Other "
          "people's details are withheld.", ""]
    for i in other:
        dom = re.sub(r"^https?://(www\.)?", "", i.url).split("/")[0]
        L.append(f"- {i.item_id}: item from {dom} — {i.identity_status} ({i.identity_anchors})")
    if not other:
        L.append("_None._")
    L += ["", "## Not found, check by hand", ""]
    lines = list(rep.get("manual", []))
    for n, s in (rep.get("sources") or {}).items():
        if s["status"] in ("skipped", "unavailable", "empty"):
            lines.append(s["summary"])
    missing = [KIND_LABEL[k] for k in ("mugshot", "bodycam", "audio911", "interrogation", "affidavit", "filing")
               if not counts.get(k)]
    if missing:
        lines.append("Expected but not found in public sources this run: " + "; ".join(missing))
    L += [f"- {x}" for x in lines] or ["_Nothing._"]
    L += ["", "## Records you could request", "",
          "Drafts only: `lc evidence request-draft CASE AGENCY --items ITEM_ID...` writes a file in drafts/ marked "
          "\"DRAFT: not sent\". You review it and send it yourself; every draft asks the agency to quote any fee first.",
          ""]
    for s in suggestions(case, cat):
        L.append(f"- {s['agency']}: {', '.join(KIND_LABEL[k] for k in s['kinds'])} — under {s['basis']}")
    drafts = sorted((case.dir / "drafts").glob("*.md")) if (case.dir / "drafts").exists() else []
    for d in drafts:
        L.append(f"- draft: `drafts/{d.name}` (not sent)")
    if not drafts and not suggestions(case, cat):
        L.append("_None suggested._")
    text = guard.scrub_secrets(red("\n".join(L) + "\n"))
    return safe_write(case.dir / "EVIDENCE.md", text)
