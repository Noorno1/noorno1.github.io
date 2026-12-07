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


@dataclass
class Result:
    source: str
    status: str = "ok"          # ok | empty | skipped | unavailable
    items: list = field(default_factory=list)
    manual: list = field(default_factory=list)   # "check by hand" lines (portal + the search to run)
    reason: str = ""
    requests: int = 0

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
        cp.write_text(scrub_secrets(json.dumps(data)), encoding="utf-8")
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

    def add(self, item: Item, text: str = "", preset: tuple[str, str] | None = None) -> Item:
        """preset=(identity_status, anchors) for a link whose identity comes from the case itself (e.g. the custody
        state's offender locator, known from identity-matched sources)."""
        judge(self.case, item, text)
        if preset:
            item.identity_status, item.identity_anchors = preset
        self.result.items.append(item)
        return item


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
