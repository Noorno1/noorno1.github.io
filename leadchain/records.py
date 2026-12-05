"""Module 2 — public records.

* CourtListener / RECAP search API (opinions + RECAP dockets). Token optional.
* DOJ press releases (justice.gov API) and FBI public pages (api.fbi.gov wanted list).
* State court portals, NamUs and registries without open APIs: links only.
* OpenCorporates (token optional) and UK Companies House (key optional) for business roles.
"""
from __future__ import annotations

import urllib.parse

import config
from guardrails import GuardrailError
from ingest import ingest_url
from net import FetchRefused, Fetcher

STATE_PORTALS = {
    "CO": ("Colorado Judicial Branch — case search (links only)", "https://www.coloradojudicial.gov/"),
    "TX": ("Texas re:SearchTX", "https://research.txcourts.gov/"),
    "CA": ("California Courts — find your court", "https://www.courts.ca.gov/find-my-court.htm"),
    "FL": ("Florida courts — clerk lookup", "https://www.flclerks.com/page/CountyClerks"),
    "NY": ("New York WebCrims / eCourts", "https://iapps.courts.state.ny.us/webcrim_attorney/"),
    "AZ": ("Arizona public access", "https://apps.supremecourt.az.gov/publicaccess/"),
    "PA": ("Pennsylvania UJS portal", "https://ujsportal.pacourts.us/CaseSearch"),
}
US_STATES = {"colorado": "CO", "texas": "TX", "california": "CA", "florida": "FL", "new york": "NY",
             "arizona": "AZ", "pennsylvania": "PA"}


def _soft_get(f: Fetcher, url, **kw):
    try:
        return f.get(url, **kw)
    except FetchRefused:
        return None
    except OSError as e:
        f.log("NOTE", url, "SKIP", 0, "", str(e))
        return None


def courtlistener(case, f: Fetcher, llm, name: str, parent_id: str, limit: int = 10) -> list:
    headers = {"Authorization": f"Token {config.COURTLISTENER_TOKEN}"} if config.COURTLISTENER_TOKEN else None
    leads = []
    for typ, label in (("o", "opinion"), ("r", "RECAP docket")):
        r = _soft_get(f, "https://www.courtlistener.com/api/rest/v4/search/",
                      params={"q": f'"{name}"', "type": typ, "order_by": "score desc"},
                      headers=headers, purpose=f"courtlistener {label}")
        if not r or r.status >= 400:
            continue
        try:
            results = r.json().get("results", [])
        except ValueError:
            continue
        for hit in results[:limit]:
            path = hit.get("absolute_url") or hit.get("docket_absolute_url") or ""
            url = urllib.parse.urljoin("https://www.courtlistener.com", path)
            title = hit.get("caseName") or hit.get("case_name") or "case"
            court = hit.get("court") or hit.get("court_citation_string") or ""
            date = hit.get("dateFiled") or hit.get("dateArgued") or ""
            rel, sc, _ = llm.judge(name, case.meta.get("case_name", ""), f"{title} {court} {hit.get('snippet', '')}")
            if not rel:
                continue
            lead = case.add_lead("document", f"CourtListener {label}: {title} ({court}, {date})", [parent_id],
                                 source_url=url, found_by="courtlistener", confidence=0.6)
            case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=f"{title} {court} {date}")
            leads.append(lead)
    return leads


def doj_press(case, f: Fetcher, llm, name: str, parent_id: str, limit: int = 10) -> list:
    r = _soft_get(f, "https://www.justice.gov/api/v1/press_releases.json",
                  params={"parameters[title]": name, "pagesize": str(limit), "sort": "date",
                          "direction": "DESC"}, purpose="doj press")
    leads = []
    if not r or r.status >= 400:
        return leads
    try:
        items = r.json().get("results", [])
    except ValueError:
        return leads
    for it in items:
        url = it.get("url", "")
        if url and not url.startswith("http"):
            url = "https://www.justice.gov" + url
        st = ingest_url(case, f, llm, url, parent_id, "doj", max_claims=6, title_hint=it.get("title", ""))
        if st["doc"]:
            leads.append(st["doc"])
    return leads


def fbi_wanted(case, f: Fetcher, llm, name: str, parent_id: str) -> list:
    r = _soft_get(f, "https://api.fbi.gov/wanted/v1/list", params={"title": name}, purpose="fbi wanted")
    leads = []
    if not r or r.status >= 400:
        return leads
    try:
        items = r.json().get("items", [])
    except ValueError:
        return leads
    for it in items[:5]:
        rel, sc, _ = llm.judge(name, "", f"{it.get('title')} {it.get('description', '')}")
        if rel:
            lead = case.add_lead("document", f"FBI public page: {it.get('title')} — {it.get('description', '')[:150]}",
                                 [parent_id], source_url=it.get("url", ""), found_by="fbi", confidence=0.7)
            case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=it.get("title", ""))
            leads.append(lead)
    return leads


def link_only(case, name: str, parent_id: str) -> list:
    """Portals without open APIs: record search links, never scrape."""
    leads = []
    loc = (case.subject.get("location") or "").lower()
    state = next((code for st, code in US_STATES.items() if st in loc), None)
    q = urllib.parse.quote(name)
    if state and case.profile == "crime":
        label, url = STATE_PORTALS[state]
        leads.append(case.add_lead("document", f"State court portal to check by hand: {label}", [parent_id],
                                   source_url=url, found_by="records:links", confidence=0.2,
                                   notes="links only — portal terms forbid automated searching"))
    if case.profile == "crime":
        leads.append(case.add_lead("document", "NamUs public search (missing/unidentified persons) — check by hand",
                                   [parent_id], source_url="https://namus.nij.ojp.gov/", found_by="records:links",
                                   confidence=0.1, notes="links only"))
        leads.append(case.add_lead("document", "FBI news and press releases search — check by hand", [parent_id],
                                   source_url=f"https://www.fbi.gov/news/press-releases?SearchableText={q}",
                                   found_by="records:links", confidence=0.1, notes="links only"))
    return leads


def companies(case, f: Fetcher, llm, company: str, parent_id: str) -> list:
    leads = []
    q = urllib.parse.quote(company)
    if config.OPENCORPORATES_TOKEN:
        r = _soft_get(f, "https://api.opencorporates.com/v0.4/companies/search",
                      params={"q": company, "api_token": config.OPENCORPORATES_TOKEN}, purpose="opencorporates")
        if r and r.status < 400:
            for c in r.json().get("results", {}).get("companies", [])[:5]:
                c = c["company"]
                lead = case.add_lead("company", f"Registry: {c['name']} ({c['jurisdiction_code']}, "
                                     f"#{c['company_number']}, status {c.get('current_status')}, "
                                     f"incorporated {c.get('incorporation_date')})", [parent_id],
                                     source_url=c["opencorporates_url"], found_by="opencorporates", confidence=0.6)
                case.add_evidence(lead.lead_id, r.url.split("api_token")[0], "source", r.raw, quote=c["name"])
                leads.append(lead)
    else:
        leads.append(case.add_lead("document", f"OpenCorporates search for '{company}' (needs free API token "
                                   f"for automated lookups)", [parent_id],
                                   source_url=f"https://opencorporates.com/companies?q={q}",
                                   found_by="records:links", confidence=0.2))
    if config.COMPANIES_HOUSE_KEY:
        import base64
        auth = base64.b64encode((config.COMPANIES_HOUSE_KEY + ":").encode()).decode()
        r = _soft_get(f, "https://api.company-information.service.gov.uk/search/companies",
                      params={"q": company}, headers={"Authorization": f"Basic {auth}"}, purpose="companies house")
        if r and r.status < 400:
            for c in r.json().get("items", [])[:5]:
                lead = case.add_lead("company", f"UK Companies House: {c.get('title')} #{c.get('company_number')} "
                                     f"({c.get('company_status')})", [parent_id],
                                     source_url="https://find-and-update.company-information.service.gov.uk"
                                                + c.get("links", {}).get("self", ""),
                                     found_by="companies-house", confidence=0.6)
                case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=c.get("title", ""))
                leads.append(lead)
    else:
        leads.append(case.add_lead("document", f"UK Companies House search for '{company}' (links only; set "
                                   f"COMPANIES_HOUSE_KEY for the API)", [parent_id],
                                   source_url=f"https://find-and-update.company-information.service.gov.uk/search?q={q}",
                                   found_by="records:links", confidence=0.2))
    if case.profile == "sales-prospect":
        leads.append(case.add_lead("document", "UAE National Economic Register — licence lookup (links only)",
                                   [parent_id], source_url="https://ner.economy.ae/", found_by="records:links",
                                   confidence=0.2, notes="check trade licence status by hand"))
    return leads


def run(case, f: Fetcher, llm, name: str | None = None, parent_id: str | None = None) -> dict:
    name = name or case.subject["name"]
    parent_id = parent_id or min(case.leads)
    stats = {}
    if case.profile != "sales-prospect":
        stats["courtlistener"] = len(courtlistener(case, f, llm, name, parent_id))
        stats["doj"] = len(doj_press(case, f, llm, name, parent_id))
        stats["fbi"] = len(fbi_wanted(case, f, llm, name, parent_id))
    stats["links"] = len(link_only(case, name, parent_id))
    company = (case.meta.get("business") or {}).get("name") or case.subject.get("employer")
    if company:
        stats["companies"] = len(companies(case, f, llm, company, parent_id))
    return stats
