"""Module 2 — public records.

* CourtListener / RECAP search API (opinions + RECAP dockets). Token optional.
* DOJ press releases (justice.gov API) and FBI public pages (api.fbi.gov wanted list).
* State court portals, NamUs and registries without open APIs: links only.
* OpenCorporates (token optional) and UK Companies House (key optional) for business roles.
"""
from __future__ import annotations

import urllib.parse

import config
import identity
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


def _ident(case, text: str, when: str = "") -> str:
    """Identity verdict for ONE API result (never the whole response, which lists other people too)."""
    if case.profile != "crime":
        return ""
    from datetime import date
    d = None
    try:
        d = date.fromisoformat((when or "")[:10]) if when else None
    except ValueError:
        pass
    st, why = identity.assess(identity.subject_identifiers(case), text, d)
    return identity.note(st, why)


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
            court_name = hit.get("court") or ""
            lead = case.add_lead("document", f"CourtListener {label}: {title} ({court}, {date})", [parent_id],
                                 source_url=url, found_by="courtlistener", confidence=0.6,
                                 notes=_ident(case, f"{title}. {court_name}. {hit.get('snippet', '')} "
                                                    f"{hit.get('docketNumber', '')}", date))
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
                                 [parent_id], source_url=it.get("url", ""), found_by="fbi", confidence=0.7,
                                 notes=_ident(case, f"{it.get('title')}. {it.get('description', '')} "
                                                    f"{' '.join(it.get('dates_of_birth_used') or [])} "
                                                    f"{it.get('place_of_birth') or ''} {it.get('field_offices') or ''}"))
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
    return leads


# ---------------------------------------------------------------- worldwide official sources
def _fold(s):
    from intl import fold
    return fold(s)


def interpol_red(case, f: Fetcher, llm, name: str, parent_id: str) -> list:
    """Interpol public red notices (wanted persons). T1."""
    parts = name.split()
    if len(parts) < 2:
        return []
    r = _soft_get(f, "https://ws-public.interpol.int/notices/v1/red",
                  params={"forename": parts[0], "name": parts[-1], "resultPerPage": "20"}, purpose="interpol red")
    leads = []
    if not r or r.status >= 400:
        return leads
    try:
        notices = r.json().get("_embedded", {}).get("notices", [])
    except ValueError:
        return leads
    for n in notices:
        full = f"{n.get('forename', '')} {n.get('name', '')}".strip()
        if _fold(parts[-1]) not in _fold(full):
            continue
        eid = n.get("entity_id", "")
        url = f"https://www.interpol.int/How-we-work/Notices/Red-Notices/View-Red-Notices#{eid.replace('/', '-')}"
        lead = case.add_lead("document", f"Interpol red notice {eid}: {full}, born {n.get('date_of_birth', '?')}, "
                             f"nationality {', '.join(n.get('nationalities') or [])}", [parent_id], source_url=url,
                             found_by="interpol", confidence=0.5,
                             notes=f"api={n.get('_links', {}).get('self', {}).get('href', '')}; "
                                   f"image={n.get('_links', {}).get('thumbnail', {}).get('href', '')}; "
                                   + _ident(case, f"{full}, born {(n.get('date_of_birth') or '').replace('/', '-')}"))
        ev = case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=full)
        ev.tier = "T1"
        leads.append(lead)
    return leads


def un_sanctions(case, f: Fetcher, llm, name: str, parent_id: str) -> list:
    """UN Security Council consolidated sanctions list (individuals and entities). T1."""
    import xml.etree.ElementTree as ET
    r = _soft_get(f, "https://scsanctions.un.org/resources/xml/en/consolidated.xml", purpose="un sanctions")
    if not r or r.status >= 400:
        return []
    try:
        root = ET.fromstring(r.body)
    except ET.ParseError:
        return []
    want = _fold(name).split()
    leads = []
    for el in list(root.iter("INDIVIDUAL")) + list(root.iter("ENTITY")):
        names = " ".join(filter(None, (el.findtext(t) for t in ("FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME"))))
        aliases = [a.findtext("ALIAS_NAME") or "" for a in el.iter("INDIVIDUAL_ALIAS")] + \
                  [a.findtext("ALIAS_NAME") or "" for a in el.iter("ENTITY_ALIAS")]
        for cand in [names] + aliases:
            if cand and all(w in _fold(cand).split() for w in want):
                ref = el.findtext("REFERENCE_NUMBER") or ""
                lead = case.add_lead("document", f"UN sanctions list {ref}: {names} — listed {el.findtext('LISTED_ON') or '?'}; "
                                     f"{(el.findtext('COMMENTS1') or '')[:200]}", [parent_id],
                                     source_url="https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list",
                                     found_by="un-sanctions", confidence=0.5,
                                     notes=_ident(case, f"{names}. born {el.findtext('.//INDIVIDUAL_DATE_OF_BIRTH/DATE') or ''} "
                                                        f"{el.findtext('.//INDIVIDUAL_DATE_OF_BIRTH/YEAR') or ''}"))
                case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=names).tier = "T1"
                leads.append(lead)
                break
    return leads


def uk_caselaw(case, f: Fetcher, llm, name: str, parent_id: str, limit: int = 10) -> list:
    """The National Archives — Find Case Law (England & Wales judgments), public Atom feed. T1."""
    import xml.etree.ElementTree as ET
    r = _soft_get(f, "https://caselaw.nationalarchives.gov.uk/atom.xml", params={"query": f'"{name}"', "per_page": str(limit)},
                  purpose="uk caselaw")
    if not r or r.status >= 400:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    try:
        entries = ET.fromstring(r.body).findall("a:entry", ns)
    except ET.ParseError:
        return []
    leads = []
    for e in entries[:limit]:
        link = e.find("a:link", ns)
        url = link.get("href") if link is not None else ""
        title = e.findtext("a:title", default="", namespaces=ns)
        st = ingest_url(case, f, llm, url, parent_id, "uk-caselaw", max_claims=6, title_hint=title) if url else None
        if st and st["doc"]:
            leads.append(st["doc"])
    return leads


def gleif(case, f: Fetcher, llm, company: str, parent_id: str) -> list:
    """Global LEI index (every country). T1."""
    r = _soft_get(f, "https://api.gleif.org/api/v1/lei-records",
                  params={"filter[fulltext]": company, "page[size]": "5"}, purpose="gleif")
    leads = []
    if not r or r.status >= 400:
        return leads
    try:
        data = r.json().get("data", [])
    except ValueError:
        return leads
    for d in data:
        ent = d.get("attributes", {}).get("entity", {})
        lei = d.get("attributes", {}).get("lei", "")
        addr = ent.get("legalAddress", {})
        lead = case.add_lead("company", f"LEI {lei}: {ent.get('legalName', {}).get('name')} — {ent.get('legalForm', {}).get('other') or ''} "
                             f"registered in {addr.get('city', '')}, {addr.get('country', '')}; status {ent.get('status')}",
                             [parent_id], source_url=f"https://search.gleif.org/#/record/{lei}", found_by="gleif",
                             confidence=0.6)
        case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=ent.get("legalName", {}).get("name", "")).tier = "T1"
        leads.append(lead)
    return leads


def france_companies(case, f: Fetcher, llm, query: str, parent_id: str) -> list:
    """Annuaire des entreprises (open French register API, includes listed directors). T1."""
    r = _soft_get(f, "https://recherche-entreprises.api.gouv.fr/search", params={"q": query, "per_page": "5"},
                  purpose="france register")
    leads = []
    if not r or r.status >= 400:
        return leads
    for c in r.json().get("results", []):
        dirs = ", ".join(f"{d.get('prenoms', '')} {d.get('nom', '')} ({d.get('qualite', '')})".strip()
                         for d in (c.get("dirigeants") or [])[:5] if d.get("type_dirigeant") == "personne physique")
        lead = case.add_lead("company", f"French register: {c.get('nom_complet')} SIREN {c.get('siren')} — "
                             f"{c.get('activite_principale', '')}; created {c.get('date_creation', '')}"
                             + (f"; directors: {dirs}" if dirs else ""), [parent_id],
                             source_url=f"https://annuaire-entreprises.data.gouv.fr/entreprise/{c.get('siren')}",
                             found_by="fr-register", confidence=0.6)
        case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=c.get("nom_complet", "")).tier = "T1"
        leads.append(lead)
    return leads


def norway_companies(case, f: Fetcher, llm, query: str, parent_id: str) -> list:
    """Brønnøysund Register Centre open API. T1."""
    r = _soft_get(f, "https://data.brreg.no/enhetsregisteret/api/enheter", params={"navn": query, "size": "5"},
                  purpose="norway register")
    leads = []
    if not r or r.status >= 400:
        return leads
    for e in (r.json().get("_embedded") or {}).get("enheter", []):
        lead = case.add_lead("company", f"Norwegian register: {e.get('navn')} org.nr {e.get('organisasjonsnummer')} — "
                             f"{(e.get('organisasjonsform') or {}).get('beskrivelse', '')}; registered "
                             f"{e.get('registreringsdatoEnhetsregisteret', '')}", [parent_id],
                             source_url=f"https://virksomhet.brreg.no/oppslag/enheter/{e.get('organisasjonsnummer')}",
                             found_by="no-register", confidence=0.6)
        case.add_evidence(lead.lead_id, r.url, "source", r.raw, quote=e.get("navn", "")).tier = "T1"
        leads.append(lead)
    return leads


def country_links(case, name: str, company: str, parent_id: str) -> list:
    """National court and company registers without open APIs: search links to check by hand."""
    import intl
    cc = case.subject.get("country")
    leads = []
    if case.profile != "sales-prospect":
        for label, url in intl.links(cc, "courts", name):
            if "searched automatically" in label:
                continue
            leads.append(case.add_lead("document", f"Check by hand: {label}", [parent_id], source_url=url,
                                       found_by="records:links", confidence=0.1, notes="links only"))
    if company:
        for label, url in intl.links(cc, "companies", company):
            if "searched automatically" in label:
                continue
            leads.append(case.add_lead("document", f"Check by hand: {label}", [parent_id], source_url=url,
                                       found_by="records:links", confidence=0.1, notes="links only"))
    return leads


def run(case, f: Fetcher, llm, name: str | None = None, parent_id: str | None = None) -> dict:
    name = name or case.subject["name"]
    parent_id = parent_id or min(case.leads)
    stats = {}
    cc = case.subject.get("country") or ""
    company = (case.meta.get("business") or {}).get("name") or case.subject.get("employer")
    if case.profile != "sales-prospect":
        if cc in ("", "US"):
            stats["courtlistener"] = len(courtlistener(case, f, llm, name, parent_id))
            stats["doj"] = len(doj_press(case, f, llm, name, parent_id))
            stats["fbi"] = len(fbi_wanted(case, f, llm, name, parent_id))
            stats["links"] = len(link_only(case, name, parent_id))
        if cc in ("", "GB"):
            stats["uk_caselaw"] = len(uk_caselaw(case, f, llm, name, parent_id))
        stats["interpol"] = len(interpol_red(case, f, llm, name, parent_id))
    stats["un_sanctions"] = len(un_sanctions(case, f, llm, company if case.profile == "sales-prospect" and company else name, parent_id))
    stats["country_links"] = len(country_links(case, name, company or "", parent_id))
    if company:
        stats["companies"] = len(companies(case, f, llm, company, parent_id))
        stats["gleif"] = len(gleif(case, f, llm, company, parent_id))
        if cc in ("FR", ""):
            stats["fr_register"] = len(france_companies(case, f, llm, company, parent_id))
        if cc == "NO":
            stats["no_register"] = len(norway_companies(case, f, llm, company, parent_id))
    return stats
