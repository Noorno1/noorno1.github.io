"""Module 1 — public digital footprint.

* Username discovery: WhatsMyName dataset (checked through our own fetcher,
  so robots.txt, rate limits and the request log apply) and Maigret (run
  from the venv with a site database pre-filtered by robots.txt and the
  guardrails).
* Public profile pages that load without logging in.
* Web and news search: DuckDuckGo HTML, GDELT. Wikipedia, Wikidata, Wayback.
* A username match stays unverified until a second signal confirms it:
  a cross-link, matching bio details, or the same profile-image hash.

The footprint is refused (guardrails.check_footprint_allowed) for victims,
relatives, minors, private witnesses and anyone not on the case with a role.
Sales profile: business identity only (company site, company accounts,
work-related posts and news); personal username sweeps are not run.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import config
from extract import social_links
from guardrails import GuardrailError, check_footprint_allowed, check_url
from image_provenance import hamming, hashes_from_bytes
from ingest import fetch_with_archive, ingest_url, subject_names
from net import FetchRefused, Fetcher
from sources import ddg_search, gdelt_articles, wayback_closest
from tiers import registered_domain, tier_of

SKIP_CATS = {"xx NSFW xx", "dating"}
SALES_CATS = {"business", "social", "blog", "video", "images", "shopping", "news"}
WMN_LOGIN_PROTECTED = {"instagram", "facebook", "linkedin"}  # profile content needs login


# ---------------------------------------------------------------- usernames
def linked_handles(case) -> list[str]:
    """Handles that a source links to the subject: accounts listed on the subject's Wikidata item (taken from
    an identity-matched article) or linked from an identity-matched page."""
    out = []
    for l in case.leads.values():
        if l.type != "account" or l.status in ("dead", "namesake?"):
            continue
        if l.found_by != "wikidata:accounts" and not l.found_by.endswith(":links"):
            continue
        m = re.search(r"https?://[^/]+/(?:@|user/|u/|in/|profile/)?([A-Za-z0-9._-]{3,30})/?$", l.source_url or "")
        if m and m.group(1).lower() not in ("home", "about", "share", "intent") and m.group(1) not in out:
            out.append(m.group(1))
    return out


def candidate_usernames(case, name: str, cap: int | None = None) -> list[str]:
    """Usernames to probe, at most `cap` (default config.MAX_HANDLES = 3): the ones the user supplied, then
    handles a source links to the subject, then guesses from the name (firstlast, first.last, ...).
    Guesses are skipped for very common names: such handles almost always belong to someone else."""
    cap = config.MAX_HANDLES if cap is None else cap
    known = list(case.subject.get("usernames", []))
    guessed = []
    if case.profile == "sales-prospect":
        biz = (case.meta.get("business") or {}).get("name", "")
        dom = (case.meta.get("business") or {}).get("domain", "")
        base = re.sub(r"[^a-z0-9]", "", biz.lower())
        guessed = [base, dom.split(".")[0] if dom else ""]
        linked = []
    else:
        from common_names import is_common
        from intl import fold
        linked = linked_handles(case)
        parts = [re.sub(r"[^a-z]", "", fold(p)) for p in name.split()]
        parts = [p for p in parts if p]
        if len(parts) >= 2:
            f, l = parts[0], parts[-1]
            guessed = [f + l, f"{f}.{l}", f"{f}_{l}", f[0] + l]
        if guessed and is_common(name):
            case.meta["handle_note"] = (f"'{name}' is a very common name: guessed usernames "
                                        f"({', '.join(guessed)}) were not probed; only supplied or source-linked "
                                        f"handles were.")
            guessed = []
    out = []
    for c in known + linked + guessed:
        if c and c not in out and 3 <= len(c) <= 30:
            out.append(c)
    return out[:cap]


def wmn_check(case, f: Fetcher, username: str, parent_id: str, max_sites: int = 0,
              workers: int = 6, deadline: float | None = None) -> list:
    data = json.loads(config.WMN_DATA.read_text())
    sites = [s for s in data["sites"] if s.get("cat") not in SKIP_CATS and "post_body" not in s
             and not s.get("valid") is False]
    if case.profile == "sales-prospect":
        sites = [s for s in sites if s.get("cat") in SALES_CATS]
    if max_sites:
        sites = sites[:max_sites]

    def probe(site):
        if deadline and time.monotonic() > deadline:
            return None  # this handle's time budget is spent
        url = site["uri_check"].replace("{account}", urllib.parse.quote(username))
        try:
            check_url(url)
            r = f.get(url, store=False, headers=site.get("headers"), purpose=f"wmn:{site['name']}", retries=0)
        except (GuardrailError, FetchRefused, OSError):
            return None
        body = r.body.decode("utf-8", errors="replace")
        hit = r.status == site["e_code"] and site["e_string"] in body
        miss = r.status == site["m_code"] and site["m_string"] in body
        if hit and not miss:
            pretty = site.get("uri_pretty", site["uri_check"]).replace("{account}", username)
            return site, pretty
        return None

    with ThreadPoolExecutor(max_workers=workers) as ex:
        hits = [h for h in ex.map(probe, sites) if h]
    leads = []
    for site, url in hits:
        leads.append(case.add_lead("account", f"Username '{username}' exists on {site['name']} "
                                   f"(category {site['cat']}) — unverified until a second signal",
                                   [parent_id], source_url=url, found_by="whatsmyname", confidence=0.25,
                                   notes="WhatsMyName (CC BY-SA 4.0) dataset match"))
    return leads


def sherlock_check(case, f: Fetcher, username: str, parent_id: str, max_sites: int = 0, workers: int = 6,
                   deadline: float | None = None) -> list:
    """Sherlock's site list (MIT), checked through LeadChain's own fetcher."""
    import glob
    paths = glob.glob(str(config.VENV_DIR / "lib" / "python3*" / "site-packages" / "sherlock_project" / "resources" / "data.json"))
    if not paths:
        f.log("NOTE", "sherlock", "SKIP", 0, "", "sherlock-project not installed in venv")
        return []
    data = {k: v for k, v in json.loads(open(paths[0]).read()).items() if not k.startswith("$")}
    sites = [(n, s) for n, s in data.items() if not s.get("isNSFW") and s.get("request_method", "GET") == "GET"
             and "request_payload" not in s and s.get("errorType") in ("status_code", "message", "response_url")
             and (not s.get("regexCheck") or re.search(s["regexCheck"], username))]
    if case.profile == "sales-prospect":
        return []  # personal-username sweeps are not part of business-identity research
    if max_sites:
        sites = sites[:max_sites]

    def probe(item):
        if deadline and time.monotonic() > deadline:
            return None
        name, s = item
        url = (s.get("urlProbe") or s["url"]).replace("{}", urllib.parse.quote(username))
        try:
            r = f.get(url, store=False, headers=s.get("headers"), purpose=f"sherlock:{name}", retries=0)
        except (GuardrailError, FetchRefused, OSError):
            return None
        body = r.body.decode("utf-8", errors="replace")
        et = s.get("errorType")
        if et == "status_code":
            codes = s.get("errorCode", 404)
            codes = codes if isinstance(codes, list) else [codes]
            hit = r.status < 300 and r.status not in codes
        elif et == "message":
            msgs = s.get("errorMsg", [])
            msgs = msgs if isinstance(msgs, list) else [msgs]
            hit = r.status < 400 and not any(m in body for m in msgs)
        else:  # response_url
            hit = r.status < 300 and _norm_url(r.url) == _norm_url(url)
        return (name, s["url"].replace("{}", username)) if hit else None

    with ThreadPoolExecutor(max_workers=workers) as ex:
        hits = [h for h in ex.map(probe, sites) if h]
    return [case.add_lead("account", f"Username '{username}' exists on {name} (Sherlock) — unverified until a "
                          f"second signal", [parent_id], source_url=url, found_by="sherlock", confidence=0.25)
            for name, url in hits]


def _norm_url(u: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", u.split("?")[0]).rstrip("/").lower()


def _maigret_bin():
    p = config.VENV_DIR / "bin" / "maigret"
    return str(p) if p.exists() else shutil.which("maigret")


def maigret_filtered_db(case, f: Fetcher, username: str, top: int = 300) -> str | None:
    """Write a Maigret DB that keeps only top-ranked sites whose check URL is
    allowed by guardrails and by the site's robots.txt."""
    import glob
    paths = glob.glob(str(config.VENV_DIR / "lib" / "python3*" / "site-packages" / "maigret" / "resources" / "data.json"))
    if not paths:
        return None
    db = json.loads(open(paths[0]).read())
    engines = db.get("engines", {})
    ranked = sorted(((n, s) for n, s in db["sites"].items() if not s.get("disabled")
                     and not set(s.get("tags", [])) & {"dating", "porn", "nsfw", "adult"}),
                    key=lambda x: x[1].get("alexaRank") or 10**9)[:top]
    keep = {}
    for name, s in ranked:
        tmpl = dict(engines.get(s.get("engine"), {}).get("site", {}))
        tmpl.update(s)
        url = tmpl.get("urlProbe") or tmpl.get("url") or ""
        url = url.replace("{urlMain}", tmpl.get("urlMain", "").rstrip("/")) \
                 .replace("{urlSubpath}", tmpl.get("urlSubpath", "")).replace("{username}", username)
        if not url.startswith("http"):
            continue
        try:
            check_url(url)
            if not f.robots_allows(url):
                f.log("GET", url, "ROBOTS", 0, "", f"maigret site {name} excluded by robots.txt")
                continue
        except GuardrailError as e:
            f.log("GET", url, "REFUSED", 0, "", f"maigret site {name} excluded: {e}")
            continue
        except OSError:
            continue
        keep[name] = s
        f.log("PLAN", url, "MAIGRET", 0, "", f"maigret will check {name}")
    out = case.raw_dir / f"maigret-db-{username}.json"
    from store import safe_write
    safe_write(out, json.dumps({"sites": keep, "engines": engines, "tags": db.get("tags", [])}))
    return str(out)


def maigret_check(case, f: Fetcher, username: str, parent_id: str, top: int = 300,
                  deadline: float | None = None) -> list:
    exe = _maigret_bin()
    if not exe:
        f.log("NOTE", "maigret", "SKIP", 0, "", "maigret not installed in venv")
        return []
    db = maigret_filtered_db(case, f, username, top)
    if not db:
        return []
    outdir = case.raw_dir / f"maigret-{username}"
    outdir.mkdir(exist_ok=True)
    cmd = [exe, username, "--db", db, "--no-autoupdate", "-a", "--no-recursion", "--no-extracting",
           "-n", "4", "--timeout", "20", "--retries", "0", "-J", "simple", "-fo", str(outdir),
           "--no-progressbar", "--no-color"]
    import os
    if os.environ.get("HTTPS_PROXY"):
        cmd += ["--proxy", os.environ["HTTPS_PROXY"]]
    left = 900 if deadline is None else int(deadline - time.monotonic())
    if left < 10:
        f.log("RUN", "maigret", "SKIP", 0, "", f"{username}: per-handle time budget spent")
        return []
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=min(900, left))
    except subprocess.TimeoutExpired:
        f.log("RUN", "maigret", "TIMEOUT", 0, "", username)
        return []
    f.log("RUN", "maigret " + username, proc.returncode, 0, "", "see raw/maigret-*/")
    leads = []
    for rep in outdir.glob("*.json"):
        try:
            data = json.loads(rep.read_text())
        except ValueError:
            continue
        for site, info in data.items():
            st = (info.get("status") or {})
            if str(st.get("status", "")).lower() != "claimed":
                continue
            url = info.get("url_user") or st.get("url")
            try:
                check_url(url)
            except GuardrailError:
                continue
            leads.append(case.add_lead("account", f"Username '{username}' found on {site} by Maigret "
                                       f"— unverified until a second signal", [parent_id], source_url=url,
                                       found_by="maigret", confidence=0.25,
                                       notes=f"tags={','.join(st.get('tags', [])[:5])}"))
    return leads


# ---------------------------------------------------------------- second signals
def confirm_accounts(case, f: Fetcher, max_accounts: int = 40) -> int:
    """Fetch public account pages (no login) and look for a second signal."""
    subj = case.subject
    known_urls = {l.source_url for l in case.leads.values() if l.type in ("account", "document") and l.source_url}
    photo_hashes = [p.get("dhash") for p in case.meta.get("photos", []) if p.get("dhash")]
    avatar_hashes: dict[str, str] = {}
    confirmed = 0
    accounts = [l for l in case.leads.values() if l.type == "account" and l.status in ("open", "expanding")]
    for acc in accounts[:max_accounts]:
        host = registered_domain(acc.source_url)
        if any(x in host for x in WMN_LOGIN_PROTECTED):
            acc.notes = (acc.notes + " | " if acc.notes else "") + "profile content needs login: not fetched"
            continue
        try:
            r = f.get(acc.source_url, purpose="account page")
        except (FetchRefused, GuardrailError, OSError):
            continue
        if r.status >= 400:
            for snap in wayback_closest(f, acc.source_url):
                case.add_lead("document", f"Archived copy of a profile that now returns HTTP {r.status} "
                              f"({snap['timestamp'][:8]})", [acc.lead_id], source_url=snap["url"],
                              found_by="wayback", confidence=0.3)
            continue
        case.add_evidence(acc.lead_id, acc.source_url, "source", r.raw, quote=r.title)
        text = r.text.lower()
        # signal 1: cross-link to another known account / site of the subject
        for href, _ in r.links:
            if href in known_urls and registered_domain(href) != host:
                case.add_evidence(acc.lead_id, href, "signal", r.raw, quote=f"cross-link to {href}")
                confirmed += 1
                break
        # signal 2: bio details (full name + location or employer)
        name_ok = subj["name"].lower() in text or any(a.lower() in text for a in subj.get("aliases", []) if a)
        extra = [x for x in (subj.get("location"), subj.get("employer")) if x]
        if name_ok and any(x.lower().split(",")[0] in text for x in extra):
            case.add_evidence(acc.lead_id, acc.source_url, "signal", r.raw, quote="bio matches name + location/employer")
            confirmed += 1
        # signal 3: same profile image hash
        img = r.meta.get("og:image") or r.meta.get("twitter:image")
        if img and img.startswith("http"):
            try:
                ir = f.get(img, store=False, purpose="avatar hash")
                if ir.status < 400 and ir.content_type.startswith("image"):
                    h = hashes_from_bytes(ir.body)["dhash"]
                    for other, oh in list(avatar_hashes.items()) + [("supplied photo", p) for p in photo_hashes]:
                        if hamming(h, oh) <= 6:
                            case.add_evidence(acc.lead_id, img, "signal", ir.raw or {"sha256": h},
                                              quote=f"same profile image hash as {other}")
                            confirmed += 1
                            break
                    avatar_hashes[acc.source_url] = h
            except Exception:
                pass
    return confirmed


# ---------------------------------------------------------------- web, news, reference
def web_and_news(case, f: Fetcher, llm, name: str, parent_id: str, budget: int = 20) -> list:
    leads = []
    ctx = case.meta.get("case_name", "")
    q_extra = " ".join(x for x in (case.subject.get("location", ""),) if x)
    queries = [f'"{name}" {ctx}'.strip(), f'"{name}" {q_extra}'.strip()]
    if case.profile == "sales-prospect":
        biz = (case.meta.get("business") or {}).get("name", "")
        queries = [f'"{biz}"', f'"{name}" "{biz}"', f'"{biz}" founder OR owner OR "managing director"']
    seen = set()
    from intl import country
    c = country(case.meta.get("subject", {}).get("country"))
    region = c["ddg"] if c else "wt-wt"
    for q in queries:
        for hit in ddg_search(f, q, region=region):
            if hit["url"] in seen:
                continue
            seen.add(hit["url"])
            rel, sc, why = llm.judge(" | ".join(subject_names(case)), ctx, hit["title"])
            if not rel and case.profile != "sales-prospect":
                continue
            t = "mention" if tier_of(hit["url"]) in ("T2", "T3") else "document"
            leads.append(case.add_lead(t, hit["title"], [parent_id], source_url=hit["url"],
                                       found_by="ddg", confidence=0.3 + 0.3 * sc))
    if case.profile != "sales-prospect":  # DuckDuckGo challenged (HTTP 202)? GDELT, Google News, Wayback CDX
        import discover
        for h in discover.news(case, f, parent_id, found_by="news"):
            if h["url"] in seen:
                continue
            seen.add(h["url"])
            leads.append(case.add_lead("mention", f"{h['title'][:200]}" + (f" [{h['date'][:10]}]" if h.get("date") else ""),
                                       [parent_id], source_url=h["url"], found_by=h["via"], confidence=0.4))
    gq = f'"{name}"' if case.profile != "sales-prospect" else f'"{(case.meta.get("business") or {}).get("name", name)}"'
    gdelt = gdelt_articles(f, gq, limit=40, start="20170101")
    if c:  # plus coverage published in the subject's own country, any language
        gdelt += gdelt_articles(f, f"{gq} sourcecountry:{c['gdelt']}", limit=30)
    for a in gdelt:
        if a["url"] in seen:
            continue
        seen.add(a["url"])
        leads.append(case.add_lead("mention", f"[{a['date'][:8]}] {a['title']} ({a['domain']})", [parent_id],
                                   source_url=a["url"], found_by="gdelt", confidence=0.4,
                                   notes=f"GDELT seen {a['date']}; language={a['language']}"))
    return leads[: budget * 3]


def reference(case, f: Fetcher, llm, name: str, parent_id: str, max_refs: int = 40) -> list:
    """Wikipedia (found by title; identity-matched in the crime profile), its cited references, and the
    Wikidata item linked from the matched article. See discover.wikipedia."""
    import discover
    names = [name] + [a for a in case.subject.get("aliases", []) if a != name] if name == case.subject["name"] else [name]
    res = discover.wikipedia(case, f, llm, parent_id, found_by="wikipedia", max_refs=max_refs, names=names)
    case.meta["wikidata_qids"] = sorted(set(case.meta.get("wikidata_qids", [])) | set(res["qids"]))
    return res["pages"] + res["refs"]


def company_site(case, f: Fetcher, llm, parent_id: str) -> list:
    """Sales profile: the company's own website (home, about, contact, blog/news)."""
    dom = (case.meta.get("business") or {}).get("domain", "")
    if not dom:
        return []
    home = dom if dom.startswith("http") else f"https://{dom}/"
    leads = []
    st = ingest_url(case, f, llm, home, parent_id, "company-site", max_claims=6, lead_type="document",
                    title_hint=f"Official website {dom}")
    if not st["doc"]:
        return leads
    leads.append(st["doc"])
    r, how = fetch_with_archive(f, home)
    if not r:
        return leads
    sub = []
    for href, label in r.links:
        if registered_domain(href) == registered_domain(home) and re.search(
                r"(?i)about|story|team|contact|journal|blog|news|press|our-|wholesale|academy", href + " " + label):
            u = href.split("#")[0]
            if u not in sub and u.rstrip("/") != home.rstrip("/"):
                sub.append(u)
    for u in sub[:8]:
        s2 = ingest_url(case, f, llm, u, st["doc"].lead_id, "company-site", max_claims=6, lead_type="document")
        if s2["doc"]:
            leads.append(s2["doc"])
    return leads


# ---------------------------------------------------------------- entry point
def run(case, f: Fetcher, llm, person: str | None = None, parent_id: str | None = None,
        usernames: bool = True, wmn_sites: int = 0, maigret_top: int = 300) -> dict:
    person = person or case.subject["name"]
    role = check_footprint_allowed(case.meta, person)  # raises GuardrailError
    root = parent_id or min(case.leads)
    fp = case.add_lead("person" if case.profile != "sales-prospect" else "company",
                       f"Digital footprint of {person} ({role}) — cluster root", [root],
                       found_by="footprint", confidence=0.9)
    stats = {"role": role, "footprint_lead": fp.lead_id}
    if case.profile == "sales-prospect":
        stats["company_site"] = len(company_site(case, f, llm, fp.lead_id))
    stats["web_news"] = len(web_and_news(case, f, llm, person, fp.lead_id))
    ref_name = (case.meta.get("business") or {}).get("name") if case.profile == "sales-prospect" else person
    stats["reference"] = len(reference(case, f, llm, ref_name or person, fp.lead_id))
    import platforms
    # only Wikidata items linked from an identity-matched article (never a name search: namesakes)
    qids = sorted(set(case.meta.get("wikidata_qids", [])))
    stats["name_sources"] = platforms.run_names(case, f, llm, person, fp.lead_id, wikidata_ids=qids)
    handles = candidate_usernames(case, person)  # after Wikidata, so source-linked handles come first
    stats["handles"] = handles
    if case.meta.get("handle_note"):
        stats["handle_note"] = case.meta["handle_note"]
    stats["platforms"] = platforms.run_handles(case, f, handles, fp.lead_id,
                                               business_only=case.profile == "sales-prospect",
                                               seconds_per_handle=config.HANDLE_SECONDS)
    if usernames:
        n = 0
        for u in handles:
            deadline = time.monotonic() + config.HANDLE_SECONDS
            run_dl = f.current_deadline() if hasattr(f, "current_deadline") else None  # v2: the run's phase budget
            if run_dl is not None:
                deadline = min(deadline, run_dl)
            n += len(wmn_check(case, f, u, fp.lead_id, max_sites=wmn_sites, deadline=deadline))
            n += len(sherlock_check(case, f, u, fp.lead_id, max_sites=wmn_sites, deadline=deadline))
            n += len(maigret_check(case, f, u, fp.lead_id, top=maigret_top, deadline=deadline))
            case.save(recompute=False)
        stats["accounts"] = n
    stats["signals"] = confirm_accounts(case, f)
    return stats
