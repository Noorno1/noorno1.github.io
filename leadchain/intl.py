"""Country support: search regions, Wikipedia language, GDELT country filter,
and public court / company register links for countries without open APIs.

Registers listed here as links are searched by hand: their terms or robots.txt
do not allow automated searching. Countries with an open, keyless API are
queried automatically in records.py (UK case law, France, Norway, GLEIF).
"""
from __future__ import annotations

import re
import unicodedata
import urllib.parse


def fold(s: str) -> str:
    """Lower-case and strip accents: 'José Müller' -> 'jose muller'."""
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


# iso2: name, aliases, ddg region, wikipedia languages, GDELT sourcecountry, courts, companies
COUNTRIES: dict[str, dict] = {
    "US": {"name": "United States", "aka": ["usa", "united states of america", "america"], "ddg": "us-en",
           "wiki": ["en"], "gdelt": "unitedstates",
           "courts": [("CourtListener (searched automatically)", "https://www.courtlistener.com/?q={q}"),
                      ("PACER case locator (account needed, check by hand)", "https://pcl.uscourts.gov/")],
           "companies": [("OpenCorporates US", "https://opencorporates.com/companies?q={q}&jurisdiction_code=us"),
                         ("SEC EDGAR company search", "https://www.sec.gov/cgi-bin/browse-edgar?company={q}&type=&dateb=&owner=include&count=40")]},
    "GB": {"name": "United Kingdom", "aka": ["uk", "england", "scotland", "wales", "northern ireland", "britain", "great britain"],
           "ddg": "uk-en", "wiki": ["en"], "gdelt": "unitedkingdom",
           "courts": [("Find Case Law, The National Archives (searched automatically)", "https://caselaw.nationalarchives.gov.uk/search?query={q}"),
                      ("BAILII", "https://www.bailii.org/cgi-bin/lucy_search_1.cgi?query={q}"),
                      ("CPS news (prosecutions)", "https://www.cps.gov.uk/search?keys={q}")],
           "companies": [("Companies House", "https://find-and-update.company-information.service.gov.uk/search?q={q}")]},
    "IE": {"name": "Ireland", "aka": ["eire", "republic of ireland"], "ddg": "ie-en", "wiki": ["en", "ga"], "gdelt": "ireland",
           "courts": [("Courts Service judgments", "https://www.courts.ie/judgments?search={q}"), ("BAILII Ireland", "https://www.bailii.org/ie/")],
           "companies": [("CRO company search", "https://core.cro.ie/search?q={q}")]},
    "CA": {"name": "Canada", "aka": [], "ddg": "ca-en", "wiki": ["en", "fr"], "gdelt": "canada",
           "courts": [("CanLII", "https://www.canlii.org/en/#search/text={q}")],
           "companies": [("Corporations Canada", "https://ised-isde.canada.ca/cc/lgcy/fdrlCrpSrch.html?crpNm={q}")]},
    "AU": {"name": "Australia", "aka": [], "ddg": "au-en", "wiki": ["en"], "gdelt": "australia",
           "courts": [("AustLII", "https://www.austlii.edu.au/cgi-bin/sinosrch.cgi?query={q}")],
           "companies": [("ABN Lookup", "https://abr.business.gov.au/Search/ResultsActive?SearchText={q}"),
                         ("ASIC registers", "https://connectonline.asic.gov.au/")]},
    "NZ": {"name": "New Zealand", "aka": ["aotearoa"], "ddg": "nz-en", "wiki": ["en"], "gdelt": "newzealand",
           "courts": [("NZLII", "https://www.nzlii.org/cgi-bin/sinosrch.cgi?query={q}")],
           "companies": [("NZ Companies Office", "https://app.companiesoffice.govt.nz/co/search?q={q}")]},
    "IN": {"name": "India", "aka": ["bharat"], "ddg": "in-en", "wiki": ["en", "hi"], "gdelt": "india",
           "courts": [("Indian Kanoon", "https://indiankanoon.org/search/?formInput={q}"),
                      ("eCourts services", "https://services.ecourts.gov.in/")],
           "companies": [("MCA company master data", "https://www.mca.gov.in/content/mca/global/en/mca/master-data/MDS.html")]},
    "PK": {"name": "Pakistan", "aka": [], "ddg": "pk-en", "wiki": ["en", "ur"], "gdelt": "pakistan",
           "courts": [("Supreme Court of Pakistan judgments", "https://www.supremecourt.gov.pk/judgement-search/")],
           "companies": [("SECP company search", "https://eservices.secp.gov.pk/eServices/NameSearch.jsp")]},
    "AE": {"name": "United Arab Emirates", "aka": ["uae", "emirates", "dubai", "abu dhabi", "sharjah", "ajman"],
           "ddg": "xa-en", "wiki": ["en", "ar"], "gdelt": "unitedarabemirates",
           "courts": [("Dubai Courts", "https://www.dc.gov.ae/"), ("Abu Dhabi Judicial Department", "https://www.adjd.gov.ae/"),
                      ("DIFC Courts judgments", "https://www.difccourts.ae/rules-decisions/judgments-orders")],
           "companies": [("UAE National Economic Register", "https://ner.economy.ae/"),
                         ("Dubai DED trade licence", "https://eservices.dubaided.gov.ae/"),
                         ("DIFC public register", "https://www.difc.ae/public-register")]},
    "SA": {"name": "Saudi Arabia", "aka": ["ksa", "riyadh", "jeddah"], "ddg": "xa-en", "wiki": ["en", "ar"], "gdelt": "saudiarabia",
           "courts": [("Ministry of Justice", "https://www.moj.gov.sa/")],
           "companies": [("Ministry of Commerce CR enquiry", "https://mc.gov.sa/en/eservices/Pages/Commercial-data.aspx")]},
    "QA": {"name": "Qatar", "aka": ["doha"], "ddg": "xa-en", "wiki": ["en", "ar"], "gdelt": "qatar",
           "courts": [("Qatar International Court", "https://www.qicdrc.gov.qa/")],
           "companies": [("QFC public register", "https://www.qfc.qa/en/public-register")]},
    "EG": {"name": "Egypt", "aka": ["cairo"], "ddg": "xa-en", "wiki": ["en", "ar"], "gdelt": "egypt", "courts": [], "companies": []},
    "ZA": {"name": "South Africa", "aka": [], "ddg": "za-en", "wiki": ["en"], "gdelt": "southafrica",
           "courts": [("SAFLII", "https://www.saflii.org/cgi-bin/sinosrch.cgi?query={q}")],
           "companies": [("CIPC enterprise search", "https://eservices.cipc.co.za/")]},
    "NG": {"name": "Nigeria", "aka": ["lagos", "abuja"], "ddg": "xa-en", "wiki": ["en"], "gdelt": "nigeria",
           "courts": [("NigeriaLII", "https://nigerialii.org/search/?q={q}")],
           "companies": [("CAC public search", "https://search.cac.gov.ng/")]},
    "KE": {"name": "Kenya", "aka": ["nairobi"], "ddg": "xa-en", "wiki": ["en", "sw"], "gdelt": "kenya",
           "courts": [("Kenya Law", "https://new.kenyalaw.org/search/?q={q}")],
           "companies": [("eCitizen business registration", "https://brs.ecitizen.go.ke/")]},
    "DE": {"name": "Germany", "aka": ["deutschland"], "ddg": "de-de", "wiki": ["de", "en"], "gdelt": "germany",
           "courts": [("Rechtsprechung im Internet (federal courts)", "https://www.rechtsprechung-im-internet.de/")],
           "companies": [("Handelsregister", "https://www.handelsregister.de/"),
                         ("Unternehmensregister", "https://www.unternehmensregister.de/")]},
    "AT": {"name": "Austria", "aka": ["österreich", "osterreich"], "ddg": "at-de", "wiki": ["de", "en"], "gdelt": "austria",
           "courts": [("RIS judgments", "https://www.ris.bka.gv.at/Judikatur/")], "companies": [("Firmenbuch (JustizOnline)", "https://justizonline.gv.at/")]},
    "CH": {"name": "Switzerland", "aka": ["schweiz", "suisse", "svizzera"], "ddg": "ch-de", "wiki": ["de", "fr", "it", "en"], "gdelt": "switzerland",
           "courts": [("Federal Supreme Court", "https://www.bger.ch/")], "companies": [("Zefix commercial register", "https://www.zefix.ch/en/search/entity/list?name={q}")]},
    "FR": {"name": "France", "aka": [], "ddg": "fr-fr", "wiki": ["fr", "en"], "gdelt": "france",
           "courts": [("Légifrance / Judilibre decisions", "https://www.courdecassation.fr/recherche-judilibre?search_api_fulltext={q}")],
           "companies": [("Annuaire des entreprises (searched automatically)", "https://annuaire-entreprises.data.gouv.fr/rechercher?terme={q}")]},
    "BE": {"name": "Belgium", "aka": ["belgique", "belgië"], "ddg": "be-fr", "wiki": ["fr", "nl", "en"], "gdelt": "belgium",
           "courts": [("Juportal", "https://juportal.be/")], "companies": [("KBO / BCE public search", "https://kbopub.economie.fgov.be/kbopub/zoeknaamfonetischform.html")]},
    "NL": {"name": "Netherlands", "aka": ["holland", "nederland"], "ddg": "nl-nl", "wiki": ["nl", "en"], "gdelt": "netherlands",
           "courts": [("Rechtspraak uitspraken", "https://uitspraken.rechtspraak.nl/#!/resultaat?zoekterm={q}")],
           "companies": [("KvK search", "https://www.kvk.nl/zoeken/?source=all&q={q}")]},
    "ES": {"name": "Spain", "aka": ["españa", "espana"], "ddg": "es-es", "wiki": ["es", "en"], "gdelt": "spain",
           "courts": [("CENDOJ case law", "https://www.poderjudicial.es/search/indexAN.jsp")], "companies": [("Registro Mercantil (BORME)", "https://www.boe.es/diario_borme/")]},
    "PT": {"name": "Portugal", "aka": [], "ddg": "pt-pt", "wiki": ["pt", "en"], "gdelt": "portugal",
           "courts": [("DGSI case law", "http://www.dgsi.pt/")], "companies": [("Publicações online de atos societários", "https://publicacoes.mj.pt/")]},
    "IT": {"name": "Italy", "aka": ["italia"], "ddg": "it-it", "wiki": ["it", "en"], "gdelt": "italy",
           "courts": [("Corte di Cassazione — SentenzeWeb", "https://www.italgiure.giustizia.it/sncass/")], "companies": [("Registro Imprese", "https://www.registroimprese.it/")]},
    "SE": {"name": "Sweden", "aka": ["sverige"], "ddg": "se-sv", "wiki": ["sv", "en"], "gdelt": "sweden",
           "courts": [("Domstolsverket — avgöranden", "https://www.domstol.se/")], "companies": [("Bolagsverket", "https://www.bolagsverket.se/")]},
    "NO": {"name": "Norway", "aka": ["norge"], "ddg": "no-no", "wiki": ["no", "en"], "gdelt": "norway",
           "courts": [("Lovdata (judgments)", "https://lovdata.no/sok?q={q}")],
           "companies": [("Brønnøysund Register (searched automatically)", "https://www.brreg.no/")]},
    "DK": {"name": "Denmark", "aka": ["danmark"], "ddg": "dk-da", "wiki": ["da", "en"], "gdelt": "denmark",
           "courts": [("Domsdatabasen", "https://domsdatabasen.dk/")], "companies": [("CVR register", "https://datacvr.virk.dk/soegeresultater?fritekst={q}")]},
    "FI": {"name": "Finland", "aka": ["suomi"], "ddg": "fi-fi", "wiki": ["fi", "en"], "gdelt": "finland",
           "courts": [("Finlex case law", "https://www.finlex.fi/en/oikeus/")], "companies": [("YTJ business information", "https://tietopalvelu.ytj.fi/")]},
    "PL": {"name": "Poland", "aka": ["polska"], "ddg": "pl-pl", "wiki": ["pl", "en"], "gdelt": "poland",
           "courts": [("Portal Orzeczeń", "https://orzeczenia.ms.gov.pl/")], "companies": [("KRS search", "https://wyszukiwarka-krs.ms.gov.pl/")]},
    "TR": {"name": "Türkiye", "aka": ["turkey", "turkiye", "istanbul", "ankara"], "ddg": "tr-tr", "wiki": ["tr", "en"], "gdelt": "turkey",
           "courts": [("Yargıtay karar arama", "https://karararama.yargitay.gov.tr/")], "companies": [("Ticaret Sicili Gazetesi", "https://www.ticaretsicil.gov.tr/")]},
    "RU": {"name": "Russia", "aka": ["russian federation"], "ddg": "ru-ru", "wiki": ["ru", "en"], "gdelt": "russia",
           "courts": [("GAS Pravosudie", "https://bsr.sudrf.ru/bigs/portal.html")], "companies": [("FNS EGRUL extract", "https://egrul.nalog.ru/")]},
    "JP": {"name": "Japan", "aka": ["nippon"], "ddg": "jp-jp", "wiki": ["ja", "en"], "gdelt": "japan",
           "courts": [("Courts in Japan — judgments", "https://www.courts.go.jp/app/hanrei_en/search")],
           "companies": [("Corporate Number Publication Site", "https://www.houjin-bangou.nta.go.jp/en/")]},
    "KR": {"name": "South Korea", "aka": ["korea", "republic of korea"], "ddg": "kr-kr", "wiki": ["ko", "en"], "gdelt": "southkorea",
           "courts": [("Supreme Court of Korea", "https://eng.scourt.go.kr/")], "companies": [("Internet Registry Office", "https://www.iros.go.kr/")]},
    "CN": {"name": "China", "aka": ["prc", "people's republic of china"], "ddg": "cn-zh", "wiki": ["zh", "en"], "gdelt": "china",
           "courts": [("China Judgments Online", "https://wenshu.court.gov.cn/")], "companies": [("National Enterprise Credit Information", "https://www.gsxt.gov.cn/")]},
    "HK": {"name": "Hong Kong", "aka": [], "ddg": "hk-tzh", "wiki": ["zh", "en"], "gdelt": "hongkong",
           "courts": [("HKLII", "https://www.hklii.hk/search?query={q}")], "companies": [("ICRIS Cyber Search Centre", "https://www.icris.cr.gov.hk/")]},
    "SG": {"name": "Singapore", "aka": [], "ddg": "sg-en", "wiki": ["en"], "gdelt": "singapore",
           "courts": [("eLitigation judgments", "https://www.elitigation.sg/gd/Home/Index?searchPhrase={q}")],
           "companies": [("ACRA Bizfile", "https://www.bizfile.gov.sg/")]},
    "MY": {"name": "Malaysia", "aka": ["kuala lumpur"], "ddg": "my-en", "wiki": ["ms", "en"], "gdelt": "malaysia",
           "courts": [("CommonLII Malaysia", "http://www.commonlii.org/my/")], "companies": [("SSM e-Search", "https://www.ssm-einfo.my/")]},
    "PH": {"name": "Philippines", "aka": ["manila"], "ddg": "ph-en", "wiki": ["en", "tl"], "gdelt": "philippines",
           "courts": [("Supreme Court e-Library", "https://elibrary.judiciary.gov.ph/")], "companies": [("SEC Philippines", "https://www.sec.gov.ph/")]},
    "ID": {"name": "Indonesia", "aka": ["jakarta"], "ddg": "id-id", "wiki": ["id", "en"], "gdelt": "indonesia",
           "courts": [("Direktori Putusan MA", "https://putusan3.mahkamahagung.go.id/search.html?q={q}")], "companies": [("AHU Online", "https://ahu.go.id/")]},
    "BR": {"name": "Brazil", "aka": ["brasil"], "ddg": "br-pt", "wiki": ["pt", "en"], "gdelt": "brazil",
           "courts": [("JusBrasil (decisions index)", "https://www.jusbrasil.com.br/busca?q={q}"), ("STF jurisprudência", "https://jurisprudencia.stf.jus.br/")],
           "companies": [("Receita Federal CNPJ", "https://solucoes.receita.fazenda.gov.br/servicos/cnpjreva/cnpjreva_solicitacao.asp")]},
    "MX": {"name": "Mexico", "aka": ["méxico"], "ddg": "mx-es", "wiki": ["es", "en"], "gdelt": "mexico",
           "courts": [("SCJN Semanario Judicial", "https://sjf2.scjn.gob.mx/busqueda-principal-tesis")], "companies": [("SIGER commerce registry", "https://rpc.economia.gob.mx/")]},
    "AR": {"name": "Argentina", "aka": [], "ddg": "ar-es", "wiki": ["es", "en"], "gdelt": "argentina",
           "courts": [("CIJ / CSJN fallos", "https://sj.csjn.gov.ar/")], "companies": [("IGJ", "https://www.argentina.gob.ar/justicia/igj")]},
}

INTERNATIONAL_LINKS = [
    ("Interpol red notices (searched automatically)", "https://www.interpol.int/How-we-work/Notices/Red-Notices/View-Red-Notices"),
    ("Europol EU Most Wanted", "https://eumostwanted.eu/"),
    ("UN Security Council sanctions list (searched automatically)", "https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list"),
    ("International Criminal Court cases", "https://www.icc-cpi.int/cases"),
    ("European Court of Human Rights (HUDOC)", "https://hudoc.echr.coe.int/eng#{%22fulltext%22:[%22{q}%22]}"),
    ("Court of Justice of the EU (CURIA)", "https://curia.europa.eu/juris/recherche.jsf?language=en&text={q}"),
    ("OpenSanctions (set OPENSANCTIONS_KEY for API)", "https://www.opensanctions.org/search/?q={q}"),
]
INTERNATIONAL_COMPANY_LINKS = [
    ("GLEIF legal entity identifiers (searched automatically)", "https://search.gleif.org/#/search/simpleSearch={q}"),
    ("OpenCorporates (worldwide)", "https://opencorporates.com/companies?q={q}"),
    ("OpenOwnership register", "https://register.openownership.org/search?q={q}"),
]


def resolve(text: str | None) -> str | None:
    """Find a country code in a location string ('Frederick, Colorado' -> US)."""
    if not text:
        return None
    t = fold(text).strip()
    if t.upper() in COUNTRIES:
        return t.upper()
    if len(t) == 2 and t.upper() == "UK":
        return "GB"
    for code, c in COUNTRIES.items():
        for n in [c["name"]] + c["aka"]:
            if re.search(r"\b" + re.escape(fold(n)) + r"\b", t):
                return code
    if re.search(r"\b(alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|"
                 r"hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|"
                 r"michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|"
                 r"new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|"
                 r"south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|"
                 r"wisconsin|wyoming)\b", t):
        return "US"
    if re.search(r"\b(ontario|quebec|british columbia|alberta|manitoba|nova scotia)\b", t):
        return "CA"
    if re.search(r"\b(new south wales|victoria|queensland|tasmania|sydney|melbourne|perth|brisbane)\b", t):
        return "AU"
    if re.search(r"\b(london|manchester|birmingham|glasgow|edinburgh|cardiff|belfast|liverpool|leeds)\b", t):
        return "GB"
    return None


def country(code: str | None) -> dict | None:
    return COUNTRIES.get((code or "").upper())


def links(code: str | None, kind: str, query: str) -> list[tuple[str, str]]:
    """kind = 'courts' | 'companies'. Country links plus the international ones."""
    q = urllib.parse.quote(query)
    c = country(code)
    out = [(f"{c['name']}: {label}", url.replace("{q}", q)) for label, url in (c or {}).get(kind, [])]
    extra = INTERNATIONAL_LINKS if kind == "courts" else INTERNATIONAL_COMPANY_LINKS
    out += [(label, url.replace("{q}", q)) for label, url in extra]
    return out
