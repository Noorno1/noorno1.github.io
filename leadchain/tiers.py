"""Source tiers.

T1 court or government records
T2 established news
T3 OSINT and everything else (including Wikipedia, company sites, social)
T4 dark web or forums (always needs-public-confirm)
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

T1_DOMAINS = {
    "courtlistener.com", "uscourts.gov", "supremecourt.gov", "justice.gov", "fbi.gov",
    "namus.nij.ojp.gov", "ojp.gov", "coloradojudicial.gov", "courts.state.co.us",
    "weld.gov", "weldgov.com", "colorado.gov", "cbi.colorado.gov",
    "opencorporates.com", "company-information.service.gov.uk", "gov.uk",
    "sec.gov", "ftc.gov", "ice.gov", "dea.gov", "atf.gov", "usmarshals.gov",
    "loc.gov",  # Library of Congress: Chronicling America scans of historic newspapers
    "gov.ae", "u.ae", "dubaided.gov.ae", "economy.ae", "ded.ae", "dubaichamber.com",
}
T1_SUFFIXES = (".gov", ".mil", ".gov.uk", ".gov.ae", ".gc.ca", ".gov.au", ".courts.gov")

T2_DOMAINS = {
    "apnews.com", "reuters.com", "bbc.com", "bbc.co.uk", "nytimes.com", "washingtonpost.com",
    "wsj.com", "cnn.com", "nbcnews.com", "abcnews.go.com", "cbsnews.com", "foxnews.com",
    "npr.org", "pbs.org", "theguardian.com", "usatoday.com", "latimes.com", "chicagotribune.com",
    "denverpost.com", "9news.com", "kdvr.com", "thedenverchannel.com", "greeleytribune.com",
    "coloradoan.com", "dailycamera.com", "cpr.org", "people.com", "time.com", "newsweek.com",
    "independent.co.uk", "telegraph.co.uk", "ft.com", "bloomberg.com", "axios.com",
    "thenationalnews.com", "gulfnews.com", "khaleejtimes.com", "arabianbusiness.com",
    "gulfbusiness.com", "zawya.com", "wam.ae", "aljazeera.com", "economist.com",
    "insideedition.com", "abc7.com", "nbcsandiego.com", "wral.com", "charlotteobserver.com",
}

T4_DOMAINS = {"reddit.com", "4chan.org", "4channel.org", "websleuths.com", "kiwifarms.net",
              "8kun.top", "lolcow.farm", "topix.com", "lipstickalley.com", "quora.com"}


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def registered_domain(url_or_host: str) -> str:
    host = host_of(url_or_host) if "/" in url_or_host else url_or_host.lower()
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in {"co", "com", "gov", "org", "ac", "net"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _in(host: str, domains: set[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def tier_of(url: str) -> str:
    if not url:
        return "T3"
    host = host_of(url)
    if host.endswith(".onion"):
        return "T4"
    if host in ("web.archive.org", "archive.org") and "/web/" in url:
        # tier of the archived original
        m = re.search(r"/web/\d+[a-z_]*/(https?://.+)$", url)
        if m:
            return tier_of(m.group(1))
    if _in(host, T4_DOMAINS):
        return "T4"
    if _in(host, T1_DOMAINS) or host.endswith(T1_SUFFIXES):
        return "T1"
    if _in(host, T2_DOMAINS):
        return "T2"
    return "T3"
