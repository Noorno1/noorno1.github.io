"""Source tiers (worldwide).

T1 court or government records (any country), and international bodies
T2 established news (wire services and major national outlets worldwide)
T3 OSINT and everything else (including Wikipedia, company sites, social)
T4 dark web or forums (always needs-public-confirm)
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

T1_DOMAINS = {
    # US
    "courtlistener.com", "uscourts.gov", "supremecourt.gov", "justice.gov", "fbi.gov", "namus.nij.ojp.gov",
    "ojp.gov", "coloradojudicial.gov", "courts.state.co.us", "weld.gov", "weldgov.com", "colorado.gov",
    "sec.gov", "loc.gov",
    # US state government portals whose domain is not .gov (official agencies: Florida DOC, courts, clerks)
    "myflorida.com", "flcourts.org", "flcourts.gov", "flclerks.com", "1dca.org", "2dca.org", "3dca.org", "4dca.org",
    "5dca.org", "6dca.org", "state.fl.us", "state.co.us", "state.id.us",
    # UK central government (gov.uk itself has no subdomain dot before "gov")
    "gov.uk",
    # international bodies
    "interpol.int", "europol.europa.eu", "eumostwanted.eu", "un.org", "icc-cpi.int", "echr.coe.int",
    "coe.int", "curia.europa.eu", "europa.eu", "icj-cij.org", "worldbank.org", "gleif.org",
    # court-record mirrors and legal information institutes
    "bailii.org", "austlii.edu.au", "nzlii.org", "saflii.org", "canlii.org", "commonlii.org", "hklii.hk",
    "kenyalaw.org", "nigerialii.org", "indiankanoon.org", "caselaw.nationalarchives.gov.uk", "judiciary.uk",
    "legislation.gov.uk", "lovdata.no", "rechtspraak.nl", "judilibre.fr", "courdecassation.fr", "legifrance.gouv.fr",
    "rechtsprechung-im-internet.de", "bger.ch", "poderjudicial.es", "dgsi.pt", "italgiure.giustizia.it",
    "domstol.se", "finlex.fi", "domsdatabasen.dk", "juportal.be", "ris.bka.gv.at", "difccourts.ae",
    "elitigation.sg", "courts.ie", "scourt.go.kr", "courts.go.jp", "court.gov.cn", "jus.br", "scjn.gob.mx",
    "csjn.gov.ar", "supremecourt.gov.pk", "ecourts.gov.in", "sci.gov.in", "judiciary.gov.ph",
    "mahkamahagung.go.id", "sudrf.ru", "yargitay.gov.tr", "qicdrc.gov.qa",
    # company registers
    "opencorporates.com", "company-information.service.gov.uk", "annuaire-entreprises.data.gouv.fr",
    "recherche-entreprises.api.gouv.fr", "brreg.no", "zefix.ch", "kvk.nl", "virk.dk", "bolagsverket.se",
    "ytj.fi", "handelsregister.de", "unternehmensregister.de", "kbopub.economie.fgov.be", "abr.business.gov.au",
    "asic.gov.au", "companiesoffice.govt.nz", "cro.ie", "bizfile.gov.sg", "icris.cr.gov.hk", "egrul.nalog.ru",
    "houjin-bangou.nta.go.jp", "economy.ae", "dubaided.gov.ae", "difc.ae", "qfc.qa", "cipc.co.za", "cac.gov.ng",
    "ssm-einfo.my", "mca.gov.in", "secp.gov.pk", "mc.gov.sa", "dubaichamber.com", "u.ae",
}
T1_SUFFIX_RE = re.compile(
    r"(\.gov|\.mil|\.gov\.[a-z]{2}|\.gob\.[a-z]{2}|\.gouv\.[a-z]{2}|\.gouv\.fr|\.govt\.nz|\.gc\.ca|\.go\.[a-z]{2}|"
    r"\.gv\.at|\.bund\.de|\.admin\.ch|\.police\.uk|\.nhs\.uk|\.parliament\.uk|\.nic\.in|\.jus\.br|"
    r"\.mp\.br|\.fgov\.be|\.overheid\.nl|\.rijksoverheid\.nl|\.politiet\.no|\.polisen\.se|\.poliisi\.fi|"
    r"\.garda\.ie|\.gc\.ca|\.int)$")

T2_DOMAINS = {
    # wire services
    "apnews.com", "reuters.com", "afp.com", "dpa.com", "efe.com", "ansa.it", "aa.com.tr", "yna.co.kr",
    "kyodonews.net", "pti.in", "xinhuanet.com",
    # US
    "nytimes.com", "washingtonpost.com", "wsj.com", "cnn.com", "nbcnews.com", "abcnews.go.com", "cbsnews.com",
    "foxnews.com", "npr.org", "pbs.org", "usatoday.com", "latimes.com", "chicagotribune.com", "denverpost.com",
    "9news.com", "kdvr.com", "thedenverchannel.com", "denver7.com", "greeleytribune.com", "coloradoan.com", "dailycamera.com",
    "cpr.org", "people.com", "time.com", "newsweek.com", "bloomberg.com", "axios.com", "insideedition.com",
    "abc7.com", "nbcsandiego.com", "wral.com", "charlotteobserver.com", "bostonglobe.com", "sfchronicle.com",
    "miamiherald.com", "seattletimes.com", "startribune.com", "nydailynews.com", "courttv.com",
    # UK and Ireland
    "bbc.com", "bbc.co.uk", "theguardian.com", "telegraph.co.uk", "thetimes.co.uk", "independent.co.uk",
    "ft.com", "news.sky.com", "itv.com", "channel4.com", "standard.co.uk", "manchestereveningnews.co.uk",
    "scotsman.com", "heraldscotland.com", "walesonline.co.uk", "belfasttelegraph.co.uk", "irishtimes.com",
    "rte.ie", "independent.ie", "irishexaminer.com", "economist.com",
    # Canada, Australia, New Zealand
    "cbc.ca", "theglobeandmail.com", "ctvnews.ca", "globalnews.ca", "thestar.com", "nationalpost.com",
    "lapresse.ca", "radio-canada.ca", "abc.net.au", "smh.com.au", "theage.com.au", "theaustralian.com.au",
    "sbs.com.au", "news.com.au", "rnz.co.nz", "nzherald.co.nz", "stuff.co.nz",
    # Gulf, Middle East, Africa
    "thenationalnews.com", "gulfnews.com", "khaleejtimes.com", "arabianbusiness.com", "gulfbusiness.com",
    "zawya.com", "wam.ae", "arabnews.com", "saudigazette.com.sa", "aljazeera.com", "thepeninsulaqatar.com",
    "gulf-times.com", "ahram.org.eg", "timesofisrael.com", "haaretz.com", "jpost.com", "news24.com",
    "timeslive.co.za", "dailymaverick.co.za", "iol.co.za", "mg.co.za", "punchng.com", "premiumtimesng.com",
    "guardian.ng", "nation.africa", "standardmedia.co.ke", "theeastafrican.co.ke", "africanews.com",
    # South Asia
    "thehindu.com", "indianexpress.com", "hindustantimes.com", "ndtv.com", "timesofindia.indiatimes.com",
    "livemint.com", "scroll.in", "dawn.com", "tribune.com.pk", "geo.tv", "thedailystar.net", "kathmandupost.com",
    # Europe
    "spiegel.de", "zeit.de", "faz.net", "sueddeutsche.de", "tagesschau.de", "dw.com", "welt.de", "derstandard.at",
    "nzz.ch", "srf.ch", "swissinfo.ch", "lemonde.fr", "lefigaro.fr", "liberation.fr", "france24.com",
    "francetvinfo.fr", "rfi.fr", "lesoir.be", "standaard.be", "vrt.be", "nos.nl", "nrc.nl", "volkskrant.nl",
    "elpais.com", "elmundo.es", "lavanguardia.com", "rtve.es", "publico.pt", "rtp.pt", "corriere.it",
    "repubblica.it", "lastampa.it", "rai.it", "svt.se", "dn.se", "nrk.no", "aftenposten.no", "yle.fi", "hs.fi",
    "dr.dk", "politiken.dk", "gazetawyborcza.pl", "tvn24.pl", "rferl.org", "meduza.io", "euronews.com",
    "politico.eu", "kathimerini.gr", "irishnews.com",
    # Asia-Pacific
    "nhk.or.jp", "japantimes.co.jp", "asahi.com", "mainichi.jp", "koreaherald.com", "koreatimes.co.kr",
    "scmp.com", "straitstimes.com", "channelnewsasia.com", "thestar.com.my", "malaymail.com", "inquirer.net",
    "rappler.com", "kompas.com", "thejakartapost.com", "bangkokpost.com", "vnexpress.net", "taipeitimes.com",
    "focustaiwan.tw",
    # Latin America
    "globo.com", "folha.uol.com.br", "estadao.com.br", "eluniversal.com.mx", "milenio.com", "jornada.com.mx",
    "clarin.com", "lanacion.com.ar", "infobae.com", "eltiempo.com", "elcomercio.pe", "latercera.com",
    "emol.com", "elnacional.com",
}

T4_DOMAINS = {"reddit.com", "4chan.org", "4channel.org", "websleuths.com", "kiwifarms.net", "8kun.top",
              "lolcow.farm", "topix.com", "lipstickalley.com", "quora.com", "2ch.net", "5ch.net", "dvach.net",
              "mumsnet.com", "digitalspy.com", "pistonheads.com", "boards.ie", "whirlpool.net.au",
              "gaiaonline.com", "voat.co", "tieba.baidu.com", "dcinside.com", "jeuxvideo.com",
              "forocoches.com", "forum.hardware.fr", "pikabu.ru", "ekşisözlük.com", "eksisozluk.com",
              "discord.com", "t.me", "telegram.me", "lihkg.com", "ptt.cc", "kaskus.co.id"}


# Mugshot aggregators: arrest photos and booking data copied from jails, shown regardless of outcome.
# Always T4 -> needs-public-confirm; never verified, never channel-safe, photos never cleared to publish.
MUGSHOT_AGGREGATORS = {
    "mugshots.com", "bustednewspaper.com", "arrests.org", "jailbase.com", "mugshotlook.com",
    "recentlyarrested.com", "mugshots.zone", "bustedmugshots.com", "arrestfiles.org", "mugshotsonline.com",
    "jailbirds.com", "mugshotsearch.org", "justmugshots.com", "flmugshots.com", "texasarrests.org",
    "gamugshots.com", "mugshot.net", "bustednewspapers.com", "localarrests.org", "arrestedandbooked.com",
}
T4_DOMAINS |= MUGSHOT_AGGREGATORS


def is_aggregator(url: str) -> bool:
    return _in(host_of(url), MUGSHOT_AGGREGATORS)


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def registered_domain(url_or_host: str) -> str:
    host = host_of(url_or_host) if "/" in url_or_host else url_or_host.lower()
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in {"co", "com", "gov", "org", "ac", "net", "go", "gob", "gouv", "govt",
                                         "edu", "or", "ne", "nic"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _in(host: str, domains: set[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


# Copies of court and agency documents on free mirrors (retest 6, U1). The text is the court's own (an opinion as
# published), so it counts as T1, but it is always labelled a copy; a newsroom's upload of a released document is a
# public-record copy at T2 (anyone can upload: identity still needs two anchors and the original should be checked).
COPY_RULES = [
    (re.compile(r"^https?://law\.justia\.com/cases/"), "T1", "copy of court opinion (Justia)"),
    (re.compile(r"^https?://caselaw\.findlaw\.com/"), "T1", "copy of court opinion (FindLaw)"),
    (re.compile(r"^https?://(?:www\.)?courtlistener\.com/opinion/"), "T1", "copy of court opinion (CourtListener)"),
    (re.compile(r"^https?://storage\.courtlistener\.com/recap/"), "T1", "free RECAP copy of a federal court filing"),
    (re.compile(r"^https?://(?:www\.|assets\.|s3\.)?documentcloud\.org/"), "T2",
     "public-record copy (DocumentCloud upload: check against the original)"),
]


def copy_label(url: str) -> str:
    """'copy of court opinion (Justia)' etc. for a document mirror, '' otherwise."""
    for rx, _, label in COPY_RULES:
        if rx.search(url or ""):
            return label
    return ""


def tier_of(url: str) -> str:
    if not url:
        return "T3"
    for rx, tier, _ in COPY_RULES:
        if rx.search(url):
            return tier
    host = host_of(url)
    if host.endswith(".onion") or host.endswith(".i2p"):
        return "T4"
    if host in ("web.archive.org", "archive.org") and "/web/" in url:
        m = re.search(r"/web/\d+[a-z_]*/(https?://.+)$", url)
        if m:
            return tier_of(m.group(1))
    if _in(host, T4_DOMAINS):
        return "T4"
    if _in(host, T1_DOMAINS) or T1_SUFFIX_RE.search(host):
        return "T1"
    if _in(host, T2_DOMAINS):
        return "T2"
    return "T3"
