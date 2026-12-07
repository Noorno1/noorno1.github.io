"""Shared adapter plumbing: results, a per-adapter cache and request budget, and the item identity check."""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import identity
from net import FetchRefused
from guardrails import GuardrailError

from .guard import check_evidence_url, scrub_secrets
from .model import Item

KIND_RULES = [  # keyword rules: the final word on a kind (an LLM answer must agree with them)
    ("bodycam", r"body[- ]?cam|body[- ]?worn|bwc\b|bodycam"),
    ("dashcam", r"dash[- ]?cam|dashboard camera|in-car (?:video|camera)"),
    ("audio911", r"\b911\b|emergency call|dispatch (?:audio|call)"),
    ("interrogation", r"interrogat|police interview|interview with (?:detectives|investigators|police|agents)|"
                      r"polygraph|(?:cbi|fbi|police|detective)s? interview|interview (?:recording|video|tape)|"
                      r"recorded interview"),
    ("confession", r"confess"),
    ("affidavit", r"affidavit|arrest warrant|search warrant"),
    ("autopsy", r"autopsy|coroner|medical examiner"),
    ("statement", r"victim impact|statement"),
    ("mugshot", r"mug ?shot|booking photo|booking"),
    ("press", r"(?:press|news) (?:conference|release|briefing)|announce"),
    ("hearing", r"hearing|sentencing|arraignment|trial|court ?room|in court|plea"),
    ("filing", r"complaint|information|motion|order|judgment|docket|filing|indictment|plea agreement|mittimus"),
]


DOCUMENT_KINDS = ("filing", "affidavit", "autopsy", "statement", "press", "docket", "mugshot")


def kind_from_text(text: str, default: str = "press", document: bool = False) -> str:
    """The first keyword rule that matches. document=True (a PDF or text file): recordings and hearings are not
    possible kinds, so a 'sentencing order' is a filing, not a hearing."""
    t = (text or "").lower()
    for kind, rx in KIND_RULES:
        if document and kind not in DOCUMENT_KINDS:
            continue
        if re.search(rx, t):
            return kind
    return default


RECORDING_KINDS = ("bodycam", "dashcam", "audio911", "interrogation", "confession")
# podcasts, reaction and commentary uploads talk about footage; they are never the footage (retest 5, G3)
COMMENTARY_RE = re.compile(r"(?i)\b(podcast|episode|ep\.\s?\d|commentary|reacts?|reaction|analy[sz]is|analy[sz]ed|"
                           r"explained|breakdown|documentary|theor(?:y|ies)|true crime|recap|my thoughts|"
                           r"what really happened|deep dive|psychologist|body language|lawyer reacts|discussion)\b")
MEDIA_TYPES = ("video", "audio", "image", "mp4", "mov", "m4v", "webm", "mp3", "wav", "m4a", "jpg", "jpeg", "png", "gif",
               "webp")
PORTAL_RE = re.compile(r"(?i)\b(offender (?:search|locator|lookup|network)|inmate (?:search|locator|lookup)|"
                       r"resident search|search form|lookup|locator)\b")


def years_of_case(case) -> set[str]:
    """Years of the subject's dated record events (fact events from identity-matched or verified sources)."""
    out = set()
    for l in case.leads.values():
        if l.found_by != "record:event" or l.status in ("not-subject", "dead"):
            continue
        m = re.search(r"\bwhen=((?:19|20)\d{2})", l.notes or "")
        if m and "certainty=fact" in (l.notes or ""):
            out.add(m.group(1))
    return out


def listing_check(case, item: Item) -> tuple[bool, str]:
    """Retest 5, G3: an item is listed only when its own title/description names the subject in full (first and
    last name, or an alias) AND carries one anchor of the case (place, court, case number, judge, facility, a year
    of the case, or a protected person of the case, by hash). A court record listed under the case's own number at
    the case's court, and a link the case itself sets (preset), are anchored by their fields. Anything else is noise:
    counted in the manifest, never listed."""
    ids = identity.subject_identifiers(case)
    if item.case_number and identity.case_number_in(ids, item.case_number) and \
            (not item.agency_or_court or identity.jurisdiction_in(ids, item.agency_or_court)):
        return True, "listed under the subject's case number"
    own = " ".join(x for x in (item.title, item.context) if x)
    if item.source_type in ("agency", "statecourt") and identity.case_number_in(ids, f"{own} {item.url}"):
        return True, "an official file named with the subject's case number"
    if not identity.name_spans(own, case.subject_names())[0]:
        return False, "the subject is not named in full (surname alone or not at all)"
    t = identity.fold(own) if hasattr(identity, "fold") else own.lower()
    anchors = []
    for tok in list(ids.get("loc") or []) + list(ids.get("jurisdiction") or []) + list(ids.get("facilities") or []):
        if tok and len(tok) > 3 and re.search(r"\b" + re.escape(identity.fold(tok)) + r"\b", t):
            anchors.append(tok)
    if identity.case_number_in(ids, own):
        anchors.append("case number")
    for j in ids.get("judges") or []:
        if re.search(r"\b" + re.escape(j) + r"\b", t):
            anchors.append(f"judge {j}")
    for y in years_of_case(case):
        if re.search(r"\b" + y + r"\b", own):
            anchors.append(y)
    import protect
    hashes = case.meta.get("redact_hashes") or {}
    if protect.scan_hits(own, hashes, [p for p in case.protected() if p.get("redact_as")], case.subject_names()) or \
            re.search(r"\[(?:victim|child victim|child|minor|relative|witness|protected)\]", own):
        anchors.append("a protected person of the case")
    if not anchors:
        return False, "names the subject but carries no anchor of the case"
    return True, ", ".join(dict.fromkeys(anchors))


OFFICIAL_OR_PRESS = ("agency", "statecourt", "courtlistener", "muckrock", "youtube", "press")


def kind_rules(item: Item) -> Item:
    """Retest 5, G3 / U4: commentary is never a recording; body-cam and booking photos need an official or press
    source AND a media file; a search/locator form is a portal (it shows no fact by itself)."""
    own = f"{item.title} {item.context[:600]}"
    if item.kind in RECORDING_KINDS and COMMENTARY_RE.search(own):
        item.notes = _note(item.notes, f"commentary/podcast upload: listed as press, never as {item.kind}")
        item.kind = "press"
    official = item.source_type in OFFICIAL_OR_PRESS or (
        item.source_type == "archive" and item.public_record_status in ("court-filed", "agency-released", "public-record"))
    media = (item.file_type or "").lower() in MEDIA_TYPES
    if item.kind == "mugshot" and (PORTAL_RE.search(item.title) or "offender locator" in (item.use_notes or "")):
        item.kind = "portal"
    if item.kind in ("bodycam", "mugshot") and not (official and media):
        item.notes = _note(item.notes, f"not listed as {item.kind}: needs an official or press source and a media "
                                       f"file (source {item.source_type}, file type {item.file_type or 'none'})")
        item.kind = "press"
    return item


def _note(notes: str, add: str) -> str:
    return add if not notes else (notes if add in notes else f"{notes}; {add}")


@dataclass
class Result:
    source: str
    status: str = "ok"          # ok | empty | skipped | unavailable
    items: list = field(default_factory=list)
    manual: list = field(default_factory=list)   # "check by hand" lines (portal + the search to run)
    reason: str = ""
    requests: int = 0
    noise: int = 0               # results not listed (G3): surname only, or no anchor of the case

    def summary(self) -> str:
        if self.status == "skipped":
            return f"{self.source}: skipped — {self.reason}"
        if self.status == "unavailable":
            return f"{self.source}: source unavailable, rerun later — {self.reason}"
        if not self.items:
            return f"{self.source}: searched, nothing found" + (f" — {self.reason}" if self.reason else "")
        return f"{self.source}: {len(self.items)} item(s)"


class Adapter:
    name = "base"
    cache_hours = 24
    min_interval = 1.0  # seconds between this adapter's own requests (on top of the Fetcher's per-host limits)

    def __init__(self, case, f, llm=None, budget: int = 10):
        self.case, self.f, self.llm, self.budget = case, f, llm, budget
        self.used = 0
        self._last = 0.0
        self.cache_dir = case.dir / "evidence" / "cache" / self.name
        self.result = Result(self.name)

    # -- requests through the shared Fetcher (robots.txt, rate limits, request log, saved raw copy)
    def get(self, url: str, params: dict | None = None, headers: dict | None = None, purpose: str = "",
            as_json: bool = False, store: bool = True):
        check_evidence_url(url)
        key = hashlib.sha256((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()[:20]
        cp = self.cache_dir / f"{key}.json"
        if as_json and cp.exists() and time.time() - cp.stat().st_mtime < self.cache_hours * 3600:
            try:
                return json.loads(cp.read_text(encoding="utf-8"))
            except ValueError:
                pass
        if self.used >= self.budget:
            raise FetchRefused(f"{self.name}: request budget ({self.budget}) used")
        self.used += 1
        self.result.requests += 1
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            getattr(self.f, "sleep", time.sleep)(wait)
        self._last = time.monotonic()
        r = self.f.get(url, params=params, headers=headers, store=store, purpose=f"evidence:{self.name} {purpose}")
        if not as_json:
            return r
        if r.status >= 400:
            raise SourceUnavailable(f"HTTP {r.status}")
        try:
            data = r.json()
        except ValueError:
            raise SourceUnavailable("the answer was not JSON") from None
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cp.write_text(redact_cache(self.case, json.dumps(data)), encoding="utf-8")
        return data

    def run(self) -> Result:
        try:
            self.search()
            if self.result.status == "ok" and not self.result.items and not self.result.reason:
                self.result.status = "empty"
        except SourceUnavailable as e:
            self.result.status, self.result.reason = "unavailable", str(e)
        except (FetchRefused, OSError) as e:
            self.result.status, self.result.reason = "unavailable", self._why(e)
        except GuardrailError as e:
            self.result.status, self.result.reason = "unavailable", f"refused by a guardrail: {e}"
        return self.result

    def _why(self, e: Exception) -> str:
        """A short reason: an unreachable host is not a robots.txt refusal."""
        msg = str(e)
        m = re.search(r"robots\.txt disallows (https?://[^/\s]+)", msg)
        if m:
            robots = getattr(self.f, "_robots", {}) or {}
            host = m.group(1)
            if host in robots and robots[host] is None:
                return f"{host.split('//')[1]} unreachable (robots.txt could not be read)"
            return f"robots.txt of {host.split('//')[1]} disallows the request"
        return f"{type(e).__name__}: {msg[:200]}"

    def search(self):
        raise NotImplementedError

    def add(self, item: Item, text: str = "", preset: tuple[str, str] | None = None, parent: Item | None = None) -> Item:
        """preset=(identity_status, anchors) for a link whose identity comes from the case itself (e.g. the custody
        state's offender locator, known from identity-matched sources). An item that fails the listing rule
        (listing_check) is counted as noise and not listed."""
        kind_rules(item)
        if parent is not None and parent in self.result.items and parent.identity_status == "matched":
            item.notes = _note(item.notes, f"attached to the identity-matched page {parent.url}")
        elif not preset:
            ok, why = listing_check(self.case, item)
            if not ok:
                self.result.noise += 1
                return item
            item.notes = _note(item.notes, f"listed: {why}")  # judged on the title and description at discovery
        judge(self.case, item, text)
        if preset:
            item.identity_status, item.identity_anchors = preset
        self.result.items.append(item)
        return item


def redact_cache(case, text: str) -> str:
    """Retest 5, G4: a raw answer is redacted before it is cached: protected people found in it are added to the
    case's redact list (by hash), then every name on the list is replaced; secrets are scrubbed."""
    import protect
    found = protect.detect(text, case.subject_names(), [])
    if found:
        protect.remember(case, found)
    return scrub_secrets(case.redact_output(text))


class SourceUnavailable(RuntimeError):
    """The source did not answer usefully: reported as 'source unavailable, rerun later', never 'none found'."""


def judge(case, item: Item, text: str = "") -> Item:
    """Two-anchor identity check for an item (name + two strong anchors: case number, court, agency, DOB or exact
    age, date of event). A court or agency record listed under the subject's own case number at that court counts
    as name + case number + court. Also sets protected_people_present / redaction_needed."""
    ids = identity.subject_identifiers(case)
    blob = " ".join(x for x in (item.title, item.context, text, f"Case {item.case_number}" if item.case_number else "",
                                item.agency_or_court) if x)
    st, why = identity.assess(ids, blob, url=item.url)
    if st == "mismatch" and why and why[-1] == "full name not found":
        own_case = item.case_number and identity.case_number_in(ids, item.case_number)
        court = item.agency_or_court and identity.jurisdiction_in(ids, item.agency_or_court)
        if own_case and court:
            st, why = "matched", ["the subject's case number", "the case's court", "listed by the court under that "
                                                                                 "case number"]
        else:
            st, why = "namesake?", ["subject not named in the item"]
    item.identity_status = {"matched": "matched", "namesake?": "namesake?", "mismatch": "not-subject"}[st]
    item.identity_anchors = ", ".join(why)
    # protected people (victims, minors, relatives, witnesses): flag, never search for them
    import protect
    review: list[str] = []
    own = " ".join(x for x in (item.title, item.context) if x)  # the item's own words, not the page it is listed on
    found = protect.detect(own, case.subject_names(), review)
    if found:
        protect.remember(case, found)
    hashes = case.meta.get("redact_hashes") or {}
    hits = protect.scan_hits(own, hashes, [p for p in case.protected() if p.get("redact_as")], case.subject_names())
    # a redacted copy (replay, saved fixtures) still shows that the text named a protected person
    placeholder = re.search(r"\[(?:victim|child victim|child|minor|relative|witness|protected)\]", own)
    present = bool(found or hits or placeholder)
    item.protected_people_present = str(present)
    item.redaction_needed = str(present)
    item.title = case.redact_output(item.title)
    return item
