"""Hard guardrails, enforced in code.

Every network request, every file write and every footprint run passes
through a function in this module. Each check raises GuardrailError;
callers do not catch it quietly.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import urlparse


class GuardrailError(RuntimeError):
    """Raised when an action would break a LeadChain guardrail."""


# ---------------------------------------------------------------- sources
# Paid people-search sites, data brokers, breach/leak databases, and
# face-recognition search. Matched against the host and its parent domains.
BLOCKED_DOMAINS = {
    # people-search / data brokers
    "spokeo.com", "whitepages.com", "beenverified.com", "truepeoplesearch.com",
    "fastpeoplesearch.com", "intelius.com", "peoplefinders.com", "radaris.com",
    "mylife.com", "instantcheckmate.com", "truthfinder.com", "pipl.com",
    "thatsthem.com", "familytreenow.com", "peoplelooker.com", "usphonebook.com",
    "zabasearch.com", "spydialer.com", "nuwber.com", "clustrmaps.com",
    "addresses.com", "anywho.com", "411.com", "peekyou.com", "publicrecordsnow.com",
    "searchpeoplefree.com", "cyberbackgroundchecks.com", "checkpeople.com",
    "ussearch.com", "rocketreach.co", "zoominfo.com", "lusha.com", "apollo.io",
    "contactout.com", "signalhire.com", "hunter.io", "192.com", "infobel.com",
    # breach / leak / stealer-log search
    "haveibeenpwned.com", "dehashed.com", "leakcheck.io", "leakcheck.net",
    "snusbase.com", "intelx.io", "weleakinfo.to", "breachdirectory.org",
    "leak-lookup.com", "leakpeek.com", "breachforums.st", "raidforums.com",
    "hudsonrock.com", "scylla.sh", "breach.vip",
    # background-check / record-reseller sites (people-search upsell) — still blocked.
    # Mugshot aggregators are NOT blocked: they are T4 leads (see tiers.MUGSHOT_AGGREGATORS).
    "rapsheets.org", "arrestrecords.com", "instantarrests.com", "uscourtrecords.org",
    "publicrecords.directory", "courtrecords.org", "recordsfinder.com", "backgroundcheck.run",
    # sex-offender registries: not used by this tool
    "nsopw.gov", "familywatchdog.us", "offendex.com", "homefacts.com",
    # face recognition search and image-similarity people search
    "pimeyes.com", "facecheck.id", "clearview.ai", "findclone.ru",
    "search4faces.com", "betaface.com", "lenso.ai", "faceonlive.com",
    "socialcatfish.com", "tineye.com", "lens.google.com", "faceagle.com", "proface.ai", "eyematch.ai",
    # PACER: every document costs money; never requested (CourtListener's free RECAP copies are used instead)
    "pacer.uscourts.gov", "pacer.gov", "pcl.uscourts.gov",
}

# Paths that log in, recover accounts or reset passwords (holehe-style probes).
BLOCKED_PATH_RE = re.compile(
    r"(?i)/(log-?in|sign-?in|signin|auth(?:orize)?|oauth|sso|session|"
    r"password|passwd|pwreset|reset|forgot|recover(?:y)?|account[-_/]?recovery|"
    r"challenge|2fa|mfa|verify-?email|users?/lookup|accounts/(?:check|lookup))(?:[/?._-]|$)"
)

BANNED_MODULES = {"holehe", "ghunt", "h8mail", "socialscan", "pimeyes", "face_recognition",
                  "deepface", "insightface", "facenet_pytorch"}


def _host_matches(host: str, domains: set[str]) -> str | None:
    host = host.lower().rstrip(".")
    parts = host.split(".")
    for i in range(len(parts) - 1):
        cand = ".".join(parts[i:])
        if cand in domains:
            return cand
    return None


def check_url(url: str) -> None:
    """Raise GuardrailError if the URL is not an allowed public source."""
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        raise GuardrailError(f"scheme not allowed: {url}")
    host = (p.hostname or "").lower()
    if not host:
        raise GuardrailError(f"no host: {url}")
    if host.endswith(".onion") or host.endswith(".i2p"):
        raise GuardrailError("dark web is not part of this build; use the Robin hook (robin_hook.py)")
    hit = _host_matches(host, BLOCKED_DOMAINS)
    if hit:
        raise GuardrailError(f"blocked source ({hit}): people-search, breach or face-recognition site")
    if BLOCKED_PATH_RE.search(p.path or "/"):
        raise GuardrailError(f"login / account-recovery endpoint refused: {url}")
    if p.username or p.password:
        raise GuardrailError("credentials in URL refused (public data only)")


def check_no_banned_modules() -> None:
    loaded = BANNED_MODULES & set(sys.modules)
    if loaded:
        raise GuardrailError(f"banned modules loaded: {sorted(loaded)}")


# ---------------------------------------------------------------- files
N8N_LEADS = Path("~/n8n/data/leads.csv").expanduser()


def _is_private_volume(path: Path) -> bool:
    s = str(path)
    # The macOS volume named "Private" mounts at /Volumes/Private (or Private 1, ...).
    return bool(re.match(r"^/Volumes/Private(?: \d+)?(?:/|$)", s))


def check_path(path: str | Path, write: bool = False) -> Path:
    p = Path(path).expanduser()
    try:
        resolved = p.resolve(strict=False)
    except OSError:
        resolved = p
    for cand in (p, resolved):
        if _is_private_volume(cand):
            raise GuardrailError(f"the volume named 'Private' is off limits: {path}")
    if write and (resolved == N8N_LEADS.resolve(strict=False) or str(p).endswith("n8n/data/leads.csv")):
        raise GuardrailError("LeadChain never writes to ~/n8n/data/leads.csv")
    return p


# ---------------------------------------------------------------- redaction
FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com",
             "live.com", "msn.com", "icloud.com", "me.com", "mac.com", "aol.com",
             "proton.me", "protonmail.com", "gmx.com", "gmx.net", "mail.com",
             "yandex.ru", "yandex.com", "zoho.com", "comcast.net", "att.net",
             "verizon.net", "sbcglobal.net", "hotmail.co.uk", "yahoo.co.uk"}
ROLE_LOCALPARTS = {"info", "sales", "hello", "contact", "support", "admin", "office",
                   "enquiries", "enquiry", "inquiries", "press", "media", "news",
                   "careers", "jobs", "hr", "orders", "wholesale", "team", "help",
                   "service", "customerservice", "marketing", "bookings", "reservations",
                   "publicinformation", "pio", "publicaffairs", "tips", "records",
                   "clerk", "communications", "pressoffice", "newsroom", "editor", "desk"}

FREE_MAIL_RE = re.compile(
    r"^(?:[a-z0-9-]+\.)?(gmail|googlemail|yahoo|ymail|rocketmail|hotmail|outlook|live|msn|icloud|me|mac|aol|"
    r"proton|protonmail|pm|gmx|web|t-online|freenet|mail|email|inbox|yandex|ya|rambler|qq|163|126|sina|sohu|"
    r"aliyun|foxmail|naver|daum|hanmail|nate|rediffmail|zoho|tutanota|tuta|seznam|wp|o2|interia|onet|libero|"
    r"virgilio|tiscali|alice|orange|wanadoo|laposte|free|sfr|bluewin|hispeed|telenet|skynet|ziggo|kpnmail|"
    r"btinternet|sky|talktalk|virginmedia|ntlworld|bigpond|optusnet|xtra|shaw|rogers|sympatico|bell|uol|bol|"
    r"terra|ig|prodigy|comcast|att|sbcglobal|verizon|cox|charter|earthlink|juno|bellsouth|emirates|eim|"
    r"omantel|batelco|libero|abv|centrum|azet|freemail|citromail|mynet|e1|ukr|i|bk|list|inbox|lycos)\."
    r"(?:[a-z]{2,3})(?:\.[a-z]{2})?$")

EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
PHONE_RE = re.compile(
    r"(?<![\w/])(?:"
    r"(?:\+|00)\d{1,3}[\s.-]?(?:\(?\d{1,4}\)?[\s.-]?)\d{2,4}[\s.-]?\d{3,4}(?:[\s.-]?\d{2,4})?"  # international
    r"|\(\d{3}\)\s?\d{3}[\s.-]\d{4}"                     # (970) 555-1234
    r"|\b\d{3}[.-]\d{3}[.-]\d{4}"                         # 970-555-1234
    r"|\b0\d{1,2}[\s-]\d{3}[\s-]\d{4}"                    # UAE/UK local 050 123 4567
    r"|\b07\d{3}\s?\d{6}\b"                                 # UK mobile 07700 900123
    r"|\b0\d{2,4}[\s/-]\d{3,4}[\s/-]?\d{3,4}\b"              # DE/FR/IT/ES/IN landlines 030 1234 5678
    r"|\b0[1-9](?:[\s.]\d{2}){4}\b"                          # FR 06 12 34 56 78
    r")(?![\w/])"
)
# "Phone: 9876543210", "WhatsApp +91 98765 43210", "Tel. 0301234567", "Handy: 0151 ..." in any common language
PHONE_CONTEXT_RE = re.compile(
    r"(?i)\b(phone|mobile|mob|tel|telephone|cell|whatsapp|call|sms|viber|téléphone|portable|telefon|handy|"
    r"móvil|movil|celular|teléfono|telefono|cellulare|telemóvel|telefoon|mobiel|телефон|هاتف|جوال|موبايل)"
    r"(\.?\s*(?:no\.?|number|nr\.?|n°|num\.?)?\s*[:\-]?\s*)(\+?\d[\d\s().-]{6,}\d)")
_SUFFIX = (r"Street|St|Avenue|Ave|Road|Rd|Drive|Dr|Lane|Ln|Trail|Trl|Court|Ct|Boulevard|Blvd|"
           r"Way|Place|Pl|Circle|Cir|Terrace|Ter|Parkway|Pkwy|Highway|Hwy|Loop|Run|Path|Crescent|Close")
ADDRESS_RE = re.compile(
    r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z][A-Za-z'-]+\s+){1,3}(?:" + _SUFFIX + r")\b\.?"
    r"(?:,?\s*(?:Apt|Apartment|Unit|Suite|Ste|#)\.?\s*[\w-]+)?"
)
RESIDENCE_RE = re.compile(
    r"\b(?:Villa|Flat|Apartment|Apt\.?)\s*(?:No\.?\s*)?\d+[A-Za-z]?(?:\s*,\s*(?:Street|St\.?|Building|Bldg\.?)\s*\d+)?",
    re.I,
)
# Street-name-first languages: "12 rue de la Paix", "Calle Mayor 5", "Via Roma 10", "Rua Augusta, 25"
_EURO_WORDS = (r"(?:rue|avenue|av\.|boulevard|bd|chemin|allée|impasse|place|quai|calle|c/|avenida|avda\.?|carrer|"
               r"paseo|plaza|camino|via|viale|piazza|corso|vicolo|rua|travessa|largo|ulica|ul\.|aleja|al\.)")
_EURO_NAME = (r"\s+(?:(?:de|del|de la|des|du|della|di|da|do|dos|das|la|le|les|l'|d')\s*){0,2}[A-ZÀ-Ý][\wÀ-ÿ'’-]+"
              r"(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'’-]+){0,3}")
# number first ("12 rue de la Paix"): never a year ("met in 2010 via Facebook" is not an address) and never the
# English "via" / "place"; street first ("Calle Mayor 5"): the number is not a year either.
_EURO_FIRST = _EURO_WORDS.replace("|via|", "|").replace("|place|", "|")
_NOT_YEAR = r"(?!(?:1[89]|20)\d{2}\b)"
EURO_STREET_RE = re.compile(
    r"(?i:\b" + _NOT_YEAR + r"\d{1,5}[a-z]?,?\s+" + _EURO_FIRST + r")" + _EURO_NAME +            # 12 rue de la Paix
    r"|(?i:\b" + _EURO_WORDS + r")" + _EURO_NAME + r",?\s*(?:n[º°o]\.?\s*)?" + _NOT_YEAR + r"\d{1,5}[a-z]?\b")   # Calle Mayor 5
# Compound street names: "Hauptstraße 12", "Kerkstraat 4", "Storgatan 8", "Østergade 3"
COMPOUND_STREET_RE = re.compile(
    r"\b[A-ZÄÖÜÅÆØ][a-zäöüßåæø-]+(?:straße|strasse|str\.|weg|gasse|platz|allee|ring|damm|ufer|steig|"
    r"straat|laan|gracht|plein|kade|singel|gatan|gata|vägen|veien|vei|gade|vej|stræde|katu|tie)\s+\d{1,4}[a-z]?\b")
# UK postcode when it follows a street or town in an address line
UK_POSTCODE_RE = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b")
# South Asia / Gulf / general: "Flat No. 302", "House No 14", "Plot 7", "H.No. 5-6-7", "Door No 12"
HOUSE_NO_RE = re.compile(r"(?i)\b(?:flat|house|h\.?\s?no|plot|door|apartment|apt|villa|building|bldg|block|sector|"
                         r"street|st)\s*(?:no\.?|number|#)?\s*[:.]?\s*\d+[a-z]?(?:[-/]\d+[a-z]?)*\b,?"
                         r"(?:\s*(?:[A-Z][a-z]+\s+)?(?:nagar|colony|road|marg|layout|enclave|phase|block|sector)\b[^,.]{0,30})?")

GPS_RE = re.compile(r"\b-?\d{1,3}\.\d{4,},\s*-?\d{1,3}\.\d{4,}\b")


def redact(text: str, mode: str = "strict", business_domains: tuple[str, ...] = (),
           protected: list[dict] | None = None) -> tuple[str, dict]:
    """Redact personal contact data and protected names.

    mode="strict"   (crime / client-research): remove phone numbers, street
                    addresses, residences, GPS coordinates and personal emails.
    mode="business" (sales-prospect): keep phones, addresses and emails only
                    when the text came from the company's own domain; role
                    emails on the company domain are always kept.
    protected: [{"name": "...", "redact_as": "[minor]"}] names replaced everywhere.
    Returns (text, counts).
    """
    counts = {"phone": 0, "email": 0, "address": 0, "gps": 0, "protected_name": 0}
    if not text:
        return text, counts
    keep_business = mode == "business" and bool(business_domains)

    def _email(m):
        local, dom = m.group(1).lower(), m.group(2).lower()
        on_biz = any(dom == d or dom.endswith("." + d) for d in business_domains)
        if dom not in FREE_MAIL and not FREE_MAIL_RE.match(dom) and (on_biz or local in ROLE_LOCALPARTS):
            return m.group(0)
        counts["email"] += 1
        return "[email redacted]"

    def _phone(m):
        if keep_business:
            return m.group(0)
        counts["phone"] += 1
        return "[phone redacted]"

    def _addr(m):
        if keep_business:
            return m.group(0)
        counts["address"] += 1
        return "[address redacted]"

    def _gps(m):
        counts["gps"] += 1
        return "[coordinates redacted]"

    def _phone_ctx(m):
        if keep_business:
            return m.group(0)
        counts["phone"] += 1
        return m.group(1) + m.group(2) + "[phone redacted]"

    def _postcode(m):
        # only when it sits in an address line (preceded by a comma or a street word)
        before = text_ref[0][max(0, m.start() - 40):m.start()]
        if keep_business or not re.search(r"(?i)(,\s*$|road|street|lane|avenue|close|drive|way|place|redacted\]\s*,?\s*$)", before):
            return m.group(0)
        counts["address"] += 1
        return "[postcode redacted]"

    text = EMAIL_RE.sub(_email, text)
    text = PHONE_CONTEXT_RE.sub(_phone_ctx, text)
    text = PHONE_RE.sub(_phone, text)
    text = EURO_STREET_RE.sub(_addr, text)
    text = COMPOUND_STREET_RE.sub(_addr, text)
    text = HOUSE_NO_RE.sub(_addr, text)
    text = ADDRESS_RE.sub(_addr, text)
    text = RESIDENCE_RE.sub(_addr, text)
    text_ref = [text]
    text = UK_POSTCODE_RE.sub(_postcode, text)
    text = GPS_RE.sub(_gps, text)
    for p in protected or []:
        label = p.get("redact_as")
        if not label or not p.get("name"):  # hashed entries are handled by the hashed redact list
            continue
        for variant in name_variants(p["name"]):
            folded = "".join((_fold(ch) or ch)[0] for ch in text).lower()
            pat = re.compile(r"\b" + re.escape(_fold(variant).lower()) + r"\b")
            spans = [m.span() for m in pat.finditer(folded)]
            for a_, b_ in reversed(spans):
                text = text[:a_] + label + text[b_:]
            counts["protected_name"] += len(spans)
    return text, counts


def _fold(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def name_variants(name: str) -> list[str]:
    """Full name first, then first name alone for multi-part names (longest first)."""
    parts = name.split()
    out = [name]
    if len(parts) >= 2:
        out.append(parts[0])
    return sorted(set(out), key=len, reverse=True)


# ---------------------------------------------------------------- people
FOOTPRINT_ROLES = {
    "crime": {"charged", "convicted", "official", "public-figure"},
    "client-research": {"official", "public-figure", "client"},
    "sales-prospect": {"business-contact", "company"},
}
PROTECTED_ROLES = {"victim", "relative", "witness", "minor", "child", "private"}


def role_of(case: dict, name: str) -> str | None:
    n = name.strip().lower()
    subj = case.get("subject", {})
    if subj.get("name", "").lower() == n or n in [a.lower() for a in subj.get("aliases", [])]:
        return subj.get("role")
    import protect
    h = protect._h(name)
    for p in case.get("people", []):
        if (p.get("name") or "").lower() == n or n in [a.lower() for a in p.get("aliases", [])] \
                or p.get("name_hash") == h or h in (p.get("alias_hashes") or []):  # protected people: hashes only
            return p.get("role")
    return None


def check_footprint_allowed(case: dict, name: str) -> str:
    """Raise unless a full footprint is allowed for this person. Default deny."""
    profile = case.get("profile", "crime")
    role = role_of(case, name)
    if role is None:
        raise GuardrailError(
            f"footprint refused for '{name}': person is not on the case with a role. "
            f"Add them with `leadchain.py add-person --role ...` first (default is deny).")
    if role in PROTECTED_ROLES:
        raise GuardrailError(
            f"footprint refused for '{name}' (role: {role}). Victims, relatives, minors and "
            f"private witnesses get no footprint, only what appears in T1/T2 coverage.")
    if role not in FOOTPRINT_ROLES.get(profile, set()):
        raise GuardrailError(f"footprint refused for '{name}': role '{role}' is not allowed "
                             f"under the '{profile}' profile")
    return role
