"""The hard rules of lc evidence, enforced in code (tests: tests/test_evidence_guardrails.py).

1. Case subjects and public figures only: refused for victims, minors, relatives, witnesses and private people.
2. No face recognition, no image-similarity people search (PimEyes, FaceCheck, ...): blocked sources.
3. No paywalls, logins, captchas or PACER purchases; robots.txt and rate limits via the shared Fetcher.
4. No dark web (.onion / .i2p refused).
5. Records requests are drafts only: this package has no mail or HTTP POST code path.
6. Secrets come from .env by name and are never printed, logged or stored (see scrub_secrets).
7. Mugshot aggregators and "remove for a fee" sites are never sources.
8. Licence honesty: a file is downloaded only when it is a public record AND its licence allows it.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from guardrails import GuardrailError, PROTECTED_ROLES, check_url
from tiers import MUGSHOT_AGGREGATORS, host_of

# never a source for this module (in addition to guardrails.BLOCKED_DOMAINS)
EVIDENCE_BLOCKED = set(MUGSHOT_AGGREGATORS) | {
    # "remove your mugshot for a fee" and arrest-record resellers
    "unpublisharrest.com", "removeslander.com", "onlinereputation.com", "mugshotremovalsite.com",
    "arrestrecords.com", "rapsheets.org", "bailbondsnews.com", "inmate-locator.com", "inmatesearcher.com",
    "vinelink.com",  # victim notification service: not a source of evidence
    # face recognition / image-similarity people search (also in guardrails.BLOCKED_DOMAINS)
    "pimeyes.com", "facecheck.id", "clearview.ai", "findclone.ru", "search4faces.com", "socialcatfish.com",
    "tineye.com", "lens.google.com", "faceonlive.com", "lenso.ai",
}
# PACER purchase flows: any *.uscourts.gov electronic-filing host (ecf.cod.uscourts.gov etc.)
PACER_RE = re.compile(r"(?i)(^|\.)(ecf|pacer|pcl)\.[a-z.]*uscourts\.gov$|(^|\.)pacer\.gov$")
IMAGE_SEARCH_PATH_RE = re.compile(r"(?i)searchbyimage|/imghp|reverse[-_]?image|/images/search\?.*rpt=imageview|"
                                  r"face[-_]?search|/upload[-_]?face")
ALLOWED_ROLES = {"crime": {"charged", "convicted", "subject", "official", "public-figure"},
                 "client-research": {"official", "public-figure"}}
# a file is downloaded only with one of these licences and one of these record statuses
FETCH_LICENCES = {"public-domain", "us-gov-work", "cc-by", "cc-by-sa", "cc0"}
FETCH_STATUSES = {"public-record", "court-filed", "agency-released"}
# token-like strings that must never appear in any output
SECRET_RE = re.compile(r"\b(?:AIza[0-9A-Za-z_\-]{30,}|ghp_[0-9A-Za-z]{30,}|sk-[0-9A-Za-z]{20,}|"
                       r"xox[abp]-[0-9A-Za-z-]{10,}|[0-9a-f]{40})\b")


def _host_in(host: str, domains: set[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def check_subject(case) -> str:
    """The subject's role if lc evidence may run for this case; GuardrailError otherwise."""
    s = case.subject
    role = (s.get("role") or "unknown").lower()
    if role in PROTECTED_ROLES:
        raise GuardrailError(f"lc evidence refused: the subject's role is '{role}'. Victims, minors, relatives, "
                             f"witnesses and private people get no evidence search.")
    import identity
    from datetime import date
    born = identity.parse_dob(s.get("dob", ""))
    if born and identity.age_on(born, date.today()) < 18:
        raise GuardrailError("lc evidence refused: the subject is a minor")
    allowed = ALLOWED_ROLES.get(case.profile, set())
    if role in allowed:
        return role
    if case.profile == "crime":
        import crimerecord
        suggested = crimerecord.suggest_role(case)
        if suggested in ("charged", "convicted"):
            return suggested
    raise GuardrailError(
        f"lc evidence refused for '{s['name']}': not established as a case subject or public figure (role "
        f"'{role}'). Run ./lc lookup first (matched, verified record events), or set the role with ./lc set-role "
        f"after checking the record sheet.")


def check_evidence_url(url: str) -> None:
    """Every URL this module requests or catalogs passes here."""
    check_url(url)  # schemes, .onion/.i2p, people-search, breach, face search, login/reset paths
    host = (urlparse(url).hostname or "").lower()
    if PACER_RE.search(host):
        raise GuardrailError(f"PACER is never used (every page costs money): {host}")
    if _host_in(host_of(url), EVIDENCE_BLOCKED):
        raise GuardrailError(f"not an evidence source (mugshot aggregator, remove-for-fee or face search): {host}")
    if IMAGE_SEARCH_PATH_RE.search(urlparse(url).path + "?" + (urlparse(url).query or "")):
        raise GuardrailError("image-similarity / face search is not allowed")


def may_fetch(item) -> tuple[bool, str]:
    """(allowed, reason). Downloads need: a public-record status, a licence that allows copies, an identity-matched
    item, no protected person in it, not a video on a third-party platform, and an allowed source."""
    if item.public_record_status not in FETCH_STATUSES:
        return False, f"not downloaded: record status '{item.public_record_status}' (links only)"
    if item.licence not in FETCH_LICENCES:
        return False, f"not downloaded: licence '{item.licence}' does not allow a copy (link only; check the licence)"
    if item.identity_status != "matched":
        return False, f"not downloaded: identity {item.identity_status}"
    if item.flag("protected_people_present"):
        return False, "not downloaded: names protected people (catalogued as a link, redacted in the sheet)"
    if item.source_type == "youtube" or "youtube.com" in item.url or "youtu.be" in item.url:
        return False, "not downloaded: video platform upload (catalog only)"
    try:
        check_evidence_url(item.url)
    except GuardrailError as e:
        return False, f"not downloaded: {e}"
    return True, "public record with a licence that allows a copy"


def scrub_secrets(text: str) -> str:
    """Replace configured secret values and token-like strings (defence in depth before anything is written)."""
    import config
    out = text or ""
    for name in ("COURTLISTENER_TOKEN", "YOUTUBE_API_KEY", "OPENCORPORATES_TOKEN", "COMPANIES_HOUSE_KEY"):
        v = config.secret(name)
        if v and len(v) >= 8:
            out = out.replace(v, "[secret]")
    return SECRET_RE.sub("[secret]", out)
