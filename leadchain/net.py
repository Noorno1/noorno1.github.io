"""Polite public fetcher.

* Checks every URL against guardrails.check_url (blocked sources, login and
  account-recovery endpoints, dark web).
* Respects robots.txt (urllib.robotparser) for every host.
* Rate-limits per host. 429 / 503 (and 403 / 202 from known rate-limited
  hosts, e.g. DuckDuckGo's bot challenge) back off exponentially, honouring
  Retry-After; a host that keeps refusing is recorded as "unavailable" for the
  run (Fetcher.unavailable, saved to case.json) and skipped until it cools down.
* Logs every request (allowed, refused or failed) to cases/<slug>/raw/requests.log.
* Stores the redacted page text in raw/ with the original SHA-256 and timestamp.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

import config
from guardrails import GuardrailError, check_url, redact
from store import now_iso, safe_append

HOST_INTERVALS = {
    "html.duckduckgo.com": 6.0, "api.gdeltproject.org": 6.0, "archive.org": 4.0,
    "web.archive.org": 4.0, "www.courtlistener.com": 1.5, "en.wikipedia.org": 1.0,
    "www.wikidata.org": 1.0, "commons.wikimedia.org": 1.0, "chroniclingamerica.loc.gov": 3.0,
    "api.opencorporates.com": 3.0,
}
MAX_BYTES = 6_000_000
# hosts that answer 403 / 202 when they rate-limit or challenge a bot (rather than as a real "forbidden")
THROTTLE_HOSTS = {"html.duckduckgo.com", "duckduckgo.com", "api.gdeltproject.org", "ws-public.interpol.int",
                  "www.bop.gov", "web.archive.org", "archive.org", "news.google.com"}
BACKOFF_BASE = 10.0   # seconds; doubles each retry
BACKOFF_CAP = 120.0
COOLDOWN = 600.0      # after giving up, skip the host for this long


def is_challenge(status: int, body: bytes, host: str) -> bool:
    """A bot challenge or rate-limit page served instead of results."""
    if status == 429:
        return True
    head = body[:20000].lower()
    if "duckduckgo" in host and (status == 202 or b"anomaly-modal" in head or b"bots use duckduckgo" in head):
        return True
    if "gdeltproject" in host and b"limit requests" in head:
        return True
    return host in THROTTLE_HOSTS and status in (202, 403)


class FetchRefused(RuntimeError):
    """robots.txt or a guardrail refused the request."""


# A PDF replayed from a tape: its text layer (the PDF itself is not kept: it cannot be redacted)
PDF_TEXT_CTYPE = "application/x-leadchain-pdf-text"


@dataclass
class Response:
    url: str
    status: int
    content_type: str
    body: bytes
    text: str = ""
    title: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    images: list[tuple[str, str]] = field(default_factory=list)  # (absolute src, alt/caption)
    raw: dict = field(default_factory=dict)  # raw_file, sha256, fetched_at

    def json(self):
        return json.loads(self.body.decode("utf-8", errors="replace"))


# navigation, "read more", related-story and teaser blocks: never part of the article (their headlines are not facts).
# The page is parsed into a tree first (tags are closed the way a browser closes them, stray end tags are ignored),
# then a block is dropped only when it is a navigation-like LEAF block: never one that holds the article
# (<article>, <main>, [itemprop=articleBody]) or more than ~600 characters of paragraph text.
NAV_TAGS = {"nav", "aside", "footer", "form", "button", "select"}
ALWAYS_NAV = {"nav", "aside", "footer"}          # dropped unless they hold the article itself
NAV_KW = {"related", "readmore", "recommended", "recommendation", "recommendations", "recirc", "teaser", "teasers",
          "sidebar", "trending", "promo", "promos", "promotion", "newsletter", "newsletters", "outbrain", "taboola",
          "popular", "mostread", "share", "sharing", "sharebar", "social", "socials", "nav", "navbar", "navigation",
          "menu", "breadcrumb", "breadcrumbs", "footer", "widget", "widgets", "carousel", "rail", "ad", "ads", "adslot",
          "advert", "advertisement", "sponsored", "subscribe", "subscription", "paywall", "comment", "comments",
          "latest", "topstories", "morestories", "morenews", "morefrom", "moreon", "alsoread", "alsolike", "seealso",
          "youmaylike", "youmayalsolike", "mostpopular", "mostviewed"}
NAV_GENERIC = {"list", "links", "link", "bar", "box", "block", "container", "wrapper", "wrap", "module", "section",
               "items", "item", "buttons", "button", "icons", "icon", "tools", "tool", "area", "panel", "content",
               "stories", "story", "news", "articles", "article", "inner", "outer", "holder", "region", "unit", "slot",
               "root", "header", "title", "heading", "label", "cta", "banner", "strip", "grid", "feed", "zone",
               "desktop", "mobile", "sticky", "primary", "secondary", "main", "top", "bottom", "count", "counter",
               "site", "page", "global", "sub", "utility", "signup", "sign", "up", "form", "modal", "overlay", "popup",
               "toolbar", "actions", "action", "controls", "group", "inline", "embed", "list"}
NAV_CONNECT = {"read", "more", "most", "also", "you", "may", "like", "from", "on", "the", "of", "to", "see", "all",
               "and", "with", "by", "in", "our"}
NAV_PREFIX = {"c", "l", "o", "u", "m", "g", "b", "js", "mntl", "is", "has"}
_WORDS = sorted(NAV_KW | NAV_GENERIC | NAV_CONNECT, key=len, reverse=True)
_GLUED = re.compile("(?:" + "|".join(map(re.escape, _WORDS)) + ")+")
_GLUED_KW = re.compile("|".join(map(re.escape, sorted(NAV_KW, key=len, reverse=True))))
NAV_ROLES = {"navigation", "complementary", "contentinfo"}
PROTECT_P_CHARS = 600
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr",
        "param", "keygen", "command"}
# a new block closes an open <p>, as in a browser
P_CLOSERS = {"p", "div", "ul", "ol", "dl", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table",
             "blockquote", "pre", "header", "footer", "nav", "aside", "main", "figure", "form", "hr", "address",
             "details", "fieldset", "figcaption", "menu"}
HEAD_OK = {"meta", "link", "title", "script", "style", "base", "noscript", "template"}


def nav_token(tok: str) -> bool:
    """A whole class token or id that names a navigation-like block ('share-bar', 'related-stories',
    'c-social-share', 'readmore'), never one that only contains such a word ('article-body', 'has-sharing-tools-x')."""
    t = (tok or "").lower().strip()
    if not t or len(t) > 40:
        return False
    parts = [p for p in re.split(r"[-_]+", t) if p]
    if parts and parts[0] in NAV_PREFIX and len(parts) > 1:
        parts = parts[1:]
    if "".join(parts) in NAV_KW:  # read-more, most-read, you-may-like
        return True
    kw = False
    for p in parts:
        if p in NAV_KW:
            kw = True
        elif p in NAV_GENERIC or p in NAV_CONNECT:
            continue
        elif _GLUED.fullmatch(p):
            kw = kw or bool(_GLUED_KW.search(p))
        else:
            return False
    return kw


class _Node:
    __slots__ = ("tag", "attrs", "kids", "plen", "tlen", "main")

    def __init__(self, tag, attrs):
        self.tag, self.attrs, self.kids = tag, attrs, []
        self.plen = self.tlen = 0
        self.main = False


class _Extractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "template", "iframe", "math", "xmp", "noembed", "noframes",
            "textarea"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "ul", "ol", "table",
             "article", "header", "footer", "blockquote", "pre", "td", "th", "dd", "dt", "figcaption", "main"}
    # Recent Python releases parse iframe/xmp/noembed/noframes (and textarea) as raw text up to their end tag, so one
    # unterminated <iframe> swallowed the rest of the page. Their content is never article text: parse them as
    # ordinary (skipped) elements. Only script and style stay raw text; <title> is ended by the first body tag.
    CDATA_CONTENT_ELEMENTS = ("script", "style")
    RCDATA_CONTENT_ELEMENTS = ("title",)

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.links, self.meta, self.images = base, [], {}, []
        self._title, self.title, self._a = False, "", None
        self.root = _Node("#root", {})
        self._stack = [self.root]
        self._skip = 0
        self._ld: list[str] | None = None
        self.ldjson: list[str] = []

    # ------------------------------------------------------------------ tree building with browser-like recovery
    def _push(self, tag, a):
        n = _Node(tag, a)
        self._stack[-1].kids.append(n)
        self._stack.append(n)
        if tag in self.SKIP:
            self._skip += 1

    def _pop_to(self, i):
        while len(self._stack) > i:
            n = self._stack.pop()
            if n.tag in self.SKIP:
                self._skip -= 1
            if n.tag == "script" and self._ld is not None:
                self.ldjson.append("".join(self._ld))
                self._ld = None

    def _open_index(self, tag):
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == tag:
                return i
        return -1

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "title":
            self._title = True
        if tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k and a.get("content"):
                self.meta[k] = a["content"]
        if tag == "link" and a.get("rel") and "me" in a.get("rel", "").split() and a.get("href"):
            self.links.append((urllib.parse.urljoin(self.base, a["href"]), "rel=me"))
        if tag == "img" and (a.get("src") or a.get("data-src")):
            src = urllib.parse.urljoin(self.base, a.get("data-src") or a.get("src"))
            if src.startswith("http"):
                self.images.append((src, (a.get("alt") or a.get("title") or "")[:200]))
        if tag == "a" and a.get("href"):
            self._a = [urllib.parse.urljoin(self.base, a["href"]), ""]
        if self._title and tag != "title" and tag not in HEAD_OK:  # an unterminated <title>
            self._title = False
        # a body-level tag closes an unterminated <head>
        hi = self._open_index("head")
        if hi > 0 and (tag == "body" or tag not in HEAD_OK):
            self._pop_to(hi)
        if tag in VOID:
            if tag in ("br", "hr"):
                self._stack[-1].kids.append("\n")
            return
        top = self._stack[-1].tag
        if top == "p" and tag in P_CLOSERS:
            self._pop_to(len(self._stack) - 1)
        elif tag in ("li", "dt", "dd", "option", "tr", "td", "th") and top == tag:
            self._pop_to(len(self._stack) - 1)
        self._push(tag, a)
        if tag == "script" and "ld+json" in a.get("type", ""):
            self._ld = []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self._title = False
        if tag == "a" and self._a:
            self.links.append((self._a[0], self._a[1].strip()[:120]))
            self._a = None
        if tag in VOID:
            return
        i = self._open_index(tag)
        if i > 0:  # close it and anything left open inside it; a stray end tag is ignored
            self._pop_to(i)

    def handle_data(self, data):
        if self._title:
            self.title += data
            return
        if self._ld is not None:
            self._ld.append(data)
            return
        if self._skip:
            return
        if self._a is not None:
            self._a[1] += data
        self._stack[-1].kids.append(data)

    # ------------------------------------------------------------------ rendering
    def _measure(self):
        """Bottom-up: text length, paragraph-text length, and whether a node holds the article container."""
        order, todo = [], [self.root]
        while todo:
            n = todo.pop()
            order.append(n)
            todo.extend(k for k in n.kids if isinstance(k, _Node))
        for n in reversed(order):
            t = p = 0
            m = n.tag in ("article", "main") or n.attrs.get("itemprop", "").lower() == "articlebody"
            for k in n.kids:
                if isinstance(k, str):
                    t += len(k.strip())
                else:
                    t += k.tlen
                    p += k.plen
                    m = m or k.main
            n.tlen, n.main = t, m
            n.plen = t if n.tag == "p" else p

    def _dropped(self, n: "_Node") -> bool:
        if n.tag in ("html", "body", "article", "main", "#root") or n.main:
            return False
        if n.tag in ALWAYS_NAV:
            return True
        if n.plen > PROTECT_P_CHARS:
            return False
        if n.tag in NAV_TAGS:
            return True
        a = n.attrs
        if a.get("role", "").lower() in NAV_ROLES:
            return True
        if "navigation" in a.get("aria-label", "").lower():
            return True
        return any(nav_token(t) for t in a.get("class", "").split()) or nav_token(a.get("id", ""))

    def _render(self, filtered: bool) -> str:
        out, todo = [], [self.root]
        while todo:
            n = todo.pop()
            if isinstance(n, str):
                out.append(n)
                continue
            if n.tag in self.SKIP or (filtered and self._dropped(n)):
                if n.tag in self.BLOCK or n.tag in NAV_TAGS:
                    out.append("\n")
                continue
            blk = n.tag in self.BLOCK
            if blk:
                out.append("\n")
                todo.append("\n")
            todo.extend(reversed(n.kids))
        return "".join(out)

    def _paragraphs(self) -> str:
        """Unfiltered paragraph text: every top-level <p> outside script/style."""
        out, todo = [], [self.root]
        while todo:
            n = todo.pop()
            if n.tag in self.SKIP:
                continue
            if n.tag == "p":
                out.append(" ".join(self._text_of(n).split()))
                continue
            todo.extend(reversed([k for k in n.kids if isinstance(k, _Node)]))
        return "\n\n".join(x for x in out if x)

    def _text_of(self, n) -> str:
        out, todo = [], [n]
        while todo:
            x = todo.pop()
            if isinstance(x, str):
                out.append(x)
            elif x.tag not in self.SKIP:
                todo.extend(reversed(x.kids))
        return "".join(out)

    def _ld_body(self) -> str:
        best = ""
        for blob in self.ldjson:
            for m in re.finditer(r'"articleBody"\s*:\s*"((?:[^"\\]|\\.)*)"', blob):
                try:
                    s = json.loads(f'"{m.group(1)}"')
                except ValueError:
                    continue
                if len(s) > len(best):
                    best = s
        return best

    @staticmethod
    def _tidy(t: str) -> str:
        t = re.sub(r"[ \t\r\f\v]+", " ", t)
        t = re.sub(r" *\n *", "\n", t)
        t = re.sub(r"\n{3,}", "\n\n", t)
        return t.strip()

    def text(self) -> str:
        self._pop_to(1)
        self._measure()
        t = self._tidy(self._render(True))
        self.meta["_extract"] = "filtered"
        self.meta["_p_chars"] = self.root.plen
        if len(t) < 400 and self.root.plen > 5000:
            t = self._tidy(self._paragraphs())
            self.meta["_extract"] = "fallback: unfiltered paragraphs (navigation filter left under 400 chars)"
        if len(t) < 400:
            ld = self._ld_body()
            if len(ld) > len(t):
                t = self._tidy(ld)
                self.meta["_extract"] = "fallback: JSON-LD articleBody"
        if len(t) < 400:
            full = self._tidy(self._render(False))
            if len(full) > len(t):
                t = full
                self.meta["_extract"] = "fallback: whole page, unfiltered"
        return t


_SCRIPT_BODY = re.compile(r"(?is)(<script\b(?![^>]*ld\+json)[^>]*>)(.*?)(</script\s*>)")
_TAG_OR_TEXT = re.compile(r"(<!--.*?-->|<[^>]*>)", re.S)
_ATTR_VAL = re.compile(r'(=\s*")([^"]*)(")')


def _redact_attr(case, v: str) -> str:
    import redaction
    return redaction.url(case, case.redact_output(v))


def redact_html(case, html: str) -> str:
    """Redact the text nodes and attribute values of a page (personal phone numbers, emails, home addresses,
    protected names); tags are kept so the page still parses the same way. Script bodies (not JSON-LD) are emptied."""
    html = _SCRIPT_BODY.sub(lambda m: m.group(1) + m.group(3), html)
    out = []
    for i, seg in enumerate(_TAG_OR_TEXT.split(html)):
        if i % 2:  # a tag or comment
            out.append(_ATTR_VAL.sub(lambda m: m.group(1) + _redact_attr(case, m.group(2)) + m.group(3), seg)
                       if not seg.startswith("<!--") else "<!-- -->")
        elif seg.strip():
            out.append(case.clean(seg))
        else:
            out.append(seg)
    return "".join(out)


def html_to_text(html: str, base: str = "") -> tuple[str, str, list, dict]:
    ex = _Extractor(base)
    try:
        ex.feed(html)
        ex.close()
    except Exception:
        pass
    ex.meta["_images"] = ex.images
    return ex.text(), " ".join(ex.title.split()), ex.links, ex.meta


class Fetcher:
    """One fetcher per case run. Thread-safe enough for sequential module use."""

    def __init__(self, case, offline: bool = False):
        self.case = case
        self.log_path: Path = case.raw_dir / "requests.log"
        self.offline = offline
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._lock = threading.Lock()
        self.count = 0
        self.errors = 0
        # trafilatura (optional) adds a main-article text; it is not required: html_to_text must work on its own
        self.use_trafilatura = True
        self.sleep = time.sleep
        self.unavailable: dict[str, dict] = {}   # host -> {status, purpose, at}
        self._cool: dict[str, float] = {}        # host -> monotonic time until which it is skipped
        self.last_headers: dict = {}
        self.last_blocked_status = None
        # retest 4, A6: Wayback CDX queries time out often and made a lookup take ~17 minutes: capped per run,
        # never retried, and switched off for the run after two failures
        self.cdx_cap = int(getattr(config, "WAYBACK_CDX_CAP", 12))   # news and other CDX searches
        self.cdx_docket_cap = 6                                      # court-document folder listings (own pool)
        self.cdx_used = 0
        self.cdx_docket_used = 0
        self.cdx_failed = 0
        ctx = ssl.create_default_context()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(context=ctx))
        if not self.log_path.exists():
            safe_append(self.log_path, "timestamp\tmethod\tstatus\tbytes\tsha256\turl\tnote")
        # retest 5, F5: the replay tape. A live lookup records every answer it got (redacted), every error and every
        # refusal, in order, so tools/check_watts.py --replay sees exactly what the live run saw
        self.tape = False
        self.before_request = None   # replay hook: (url, purpose) -> raises FetchRefused where the live run was refused
        # v2 (R1/R5): phase deadline, fail-fast on refusals, a prefetch memo filled by parallel readers, and parsing
        # of the RECORDED (redacted) answer so a live run and its replay read exactly the same bytes
        self._host_locks: dict[str, threading.Lock] = {}
        self.deadline: float | None = None    # time.monotonic() after which no new request is made
        self.fast_fail = False                # True: a 429/403/challenge marks the host unavailable at once
        self.parse_recorded = False
        self.memo: dict[str, tuple] = {}      # url -> (status, ctype, body, final) from prefetch()
        self._tl = threading.local()          # a per-thread deadline (discovery producers keep their own)
        self.memo_hits = 0

    # ---------------------------------------------------------------- replay tape
    def start_tape(self):
        """Record this run's answers to raw/tape/index.jsonl (an earlier run's tape is kept under another name)."""
        d = self.case.raw_dir / "tape"
        d.mkdir(parents=True, exist_ok=True)
        idx = d / "index.jsonl"
        if idx.exists() and idx.stat().st_size:
            idx.rename(d / f"index-{now_iso().replace(':', '').replace('-', '')}.jsonl")
        idx.write_text("", encoding="utf-8")
        self.tape = True

    def recorded_form(self, body: bytes, ctype: str) -> tuple[bytes | None, str]:
        """The redacted form of an answer, as the tape and the page cache keep it: PDF -> its text layer, HTML ->
        redacted HTML, text/JSON -> redacted text; images and other binaries -> (None, ctype)."""
        low = (ctype or "").lower()
        if ctype == PDF_TEXT_CTYPE:
            return body, ctype
        if "pdf" in low or body[:5] == b"%PDF-":
            return self.case.clean(pdf_text(body)).encode("utf-8"), PDF_TEXT_CTYPE
        if low.startswith("image/"):
            return None, ctype
        if "html" in low or body[:200].lstrip().lower().startswith((b"<!doctype html", b"<html")):
            return redact_html(self.case, body.decode(_charset(ctype), errors="replace")).encode("utf-8"), ctype
        if any(x in low for x in ("json", "xml", "text", "javascript")) or not low:
            return self.case.clean(body.decode(_charset(ctype), errors="replace")).encode("utf-8"), ctype
        return None, ctype

    def _tape(self, url: str, **entry):
        if not self.tape:
            return
        import json as _json
        d = self.case.raw_dir / "tape"
        body = entry.pop("body", None)
        ctype = entry.get("ctype", "") or ""
        if body:
            sha = hashlib.sha256(body).hexdigest()
            low = ctype.lower()
            out = None
            if low.startswith("image/"):
                entry["media"] = f"media/{sha[:16]}"  # collect_photos keeps the image there; never copied here
            else:
                out, ct2 = self.recorded_form(body, ctype)
                if ct2 != ctype:
                    entry["ctype"] = ct2
            if out is not None:
                name = f"{sha[:16]}.gz"
                if not (d / name).exists():
                    (d / name).write_bytes(gzip.compress(out))
                entry["body"] = name
        safe_append(d / "index.jsonl", _json.dumps({"url": url, **entry}, sort_keys=True))

    # ---------------------------------------------------------------- logging
    def log(self, method, url, status, nbytes=0, sha="", note=""):
        tally = getattr(self._tl, "tally", None)  # per-thread answer count (a discovery producer's report)
        if tally is not None:
            tally["answered" if isinstance(status, int) and status < 400 else "failed"] += 1
        safe_append(self.log_path, "\t".join(str(x) for x in
                    (now_iso(), method, status, nbytes, sha[:16], url, note.replace("\t", " "))))

    # ---------------------------------------------------------------- politeness
    def _wait(self, host: str):
        """Per-host spacing (R1, v2): one lock PER HOST, so a slow or rate-limited host never holds up the others
        (the old single lock made every thread wait for the slowest host)."""
        gap = HOST_INTERVALS.get(host, config.DEFAULT_MIN_INTERVAL)
        with self._lock:
            hl = self._host_locks.setdefault(host, threading.Lock())
        with hl:
            last = self._last.get(host, 0.0)
            delta = time.monotonic() - last
            if delta < gap:
                self.sleep(gap - delta)
            self._last[host] = time.monotonic()

    def cooling(self, host: str) -> bool:
        """True while a host that kept refusing is being left alone."""
        return self._cool.get(host, 0.0) > time.monotonic()

    def mark_unavailable(self, host: str, status, purpose: str = "", note: str = ""):
        self._cool[host] = time.monotonic() + COOLDOWN
        entry = {"status": str(status), "purpose": purpose, "at": now_iso(),
                 "note": note or f"rate-limited or challenged (HTTP {status}); skipped for the rest of the run"}
        self.unavailable[host] = entry
        self.log("NOTE", host, "UNAVAILABLE", 0, "", f"{entry['note']} {purpose}")
        try:  # remembered in case.json so the report can say which sources could not be searched
            self.case.meta.setdefault("unavailable_sources", {})[host] = entry
        except AttributeError:
            pass

    @staticmethod
    def _backoff(attempt: int, retry_after: str | None) -> float:
        wait = min(BACKOFF_BASE * (2 ** (attempt - 1)), BACKOFF_CAP)
        if retry_after:
            try:
                wait = min(max(wait, float(retry_after)), BACKOFF_CAP * 2)
            except ValueError:
                pass
        return wait

    def _raw_get(self, url: str, headers: dict | None = None, timeout=None) -> tuple[int, str, bytes, str]:
        h = {"User-Agent": config.USER_AGENT, "Accept-Encoding": "gzip, deflate",
             "Accept": "text/html,application/json;q=0.9,*/*;q=0.5", "Accept-Language": "en"}
        h.update(headers or {})
        req = urllib.request.Request(url, headers=h)
        try:
            with self._opener.open(req, timeout=timeout or config.HTTP_TIMEOUT) as r:
                body = r.read(MAX_BYTES + 1)[:MAX_BYTES]
                enc = r.headers.get("Content-Encoding", "")
                status, ctype, final = r.status, r.headers.get("Content-Type", ""), r.geturl()
                self.last_headers = dict(r.headers.items())
        except urllib.error.HTTPError as e:
            body = e.read(MAX_BYTES) if e.fp else b""
            enc = e.headers.get("Content-Encoding", "") if e.headers else ""
            status, ctype, final = e.code, (e.headers.get("Content-Type", "") if e.headers else ""), url
            self.last_headers = dict(e.headers.items()) if e.headers else {}
        if enc == "gzip":
            try:
                body = gzip.decompress(body)
            except OSError:
                pass
        elif enc == "deflate":
            try:
                body = zlib.decompress(body)
            except zlib.error:
                pass
        return status, ctype, body, final

    def robots_allows(self, url: str) -> bool:
        p = urllib.parse.urlparse(url)
        key = f"{p.scheme}://{p.netloc}"
        if key not in self._robots:
            robots_url = key + "/robots.txt"
            rp = urllib.robotparser.RobotFileParser()
            try:
                self._wait(p.hostname or "")
                status, _, body, _ = self._raw_get(robots_url, timeout=15)
                self.log("GET", robots_url, status, len(body), "", "robots.txt")
                if status >= 500:
                    rp = None  # server error: treat as disallow-all
                elif status >= 400:
                    rp.parse([])  # no robots.txt: allowed
                else:
                    rp.parse(body.decode("utf-8", errors="replace").splitlines())
            except Exception as e:  # unreachable host
                self.log("GET", robots_url, "ERR", 0, "", f"robots unreachable: {e}")
                self.errors += 1
                rp = None
            self._robots[key] = rp
        rp = self._robots[key]
        if rp is None:
            return False
        return rp.can_fetch("LeadChain", url)

    # ---------------------------------------------------------------- main entry
    def get(self, url: str, params: dict | None = None, store: bool = True, purpose: str = "",
            headers: dict | None = None, retries: int = 2) -> Response:
        if params:
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        try:
            check_url(url)
        except GuardrailError as e:
            self.log("GET", url, "REFUSED", 0, "", f"guardrail: {e}")
            raise
        if self.offline:
            self.log("GET", url, "OFFLINE", 0, "", purpose)
            raise FetchRefused("offline mode")
        if self.before_request is not None:
            self.before_request(url, purpose)
        dl = self.current_deadline()
        if dl is not None and url not in self.memo and time.monotonic() > dl:
            self.log("GET", url, "SKIP", 0, "", f"phase time budget used {purpose}")
            self._tape(url, refused="deadline")
            raise FetchRefused("the phase's time budget is used")
        if not self.robots_allows(url):
            unreachable = self._robots.get(f"{urllib.parse.urlparse(url).scheme}://{urllib.parse.urlparse(url).netloc}", 0) is None
            self.log("GET", url, "ROBOTS", 0, "", ("host unreachable / robots.txt unavailable, not fetched "
                                                   if unreachable else "disallowed by robots.txt ") + purpose)
            self._tape(url, refused="robots")
            raise FetchRefused(f"host unreachable (robots.txt could not be read): {url}" if unreachable
                               else f"robots.txt disallows {url}")
        host = urllib.parse.urlparse(url).hostname or ""
        cdx = "web.archive.org/cdx/" in url
        if cdx:
            docket = "court docket" in purpose
            used, cap = (self.cdx_docket_used, self.cdx_docket_cap) if docket else (self.cdx_used, self.cdx_cap)
            if used >= cap or self.cdx_failed >= 2:
                why = (f"Wayback CDX cap reached ({cap} queries per run)" if used >= cap
                       else "Wayback CDX timed out twice; skipped for the rest of the run")
                if "web.archive.org (CDX search)" not in self.unavailable:
                    self.mark_unavailable("web.archive.org (CDX search)", "cap", purpose, note=why)
                self.log("GET", url, "SKIP", 0, "", f"{why} {purpose}")
                raise FetchRefused(why)
            if docket:
                self.cdx_docket_used += 1
            else:
                self.cdx_used += 1
            retries = 0
        if self.cooling(host):
            self.log("GET", url, "SKIP", 0, "", f"host unavailable (cooling down after repeated refusals) {purpose}")
            self._tape(url, refused="cooling")
            raise FetchRefused(f"{host} is unavailable for now (rate-limited)")
        attempt = 0
        while True:
            memo = self.memo.pop(url, None)
            if memo is None:
                self._wait(host)
            try:
                if memo is not None:  # read in parallel by prefetch(): logged and taped now, in analysis order
                    if isinstance(memo, BaseException):
                        raise memo
                    status, ctype, body, final = memo
                    self.memo_hits += 1
                else:
                    status, ctype, body, final = (self._raw_get(url, headers, timeout=20) if cdx
                                                  else self._raw_get(url, headers))
            except Exception as e:
                self.log("GET", url, "ERR", 0, "", f"{type(e).__name__}: {e} {purpose}")
                self._tape(url, error=f"{type(e).__name__}: {e}"[:300])
                self.errors += 1
                if cdx:
                    self.cdx_failed += 1
                if attempt < retries:
                    attempt += 1
                    self.sleep(3 * attempt)
                    continue
                raise
            sha = hashlib.sha256(body).hexdigest()
            self.log("GET", url, status, len(body), sha, purpose)
            self._tape(url, status=status, ctype=ctype, final=final, body=body)
            self.count += 1
            throttled = is_challenge(status, body, host)
            limit = max(retries, 3) if throttled and retries > 0 else retries  # retries=0 (probes): no waiting
            if self.fast_fail and (throttled or status in (401, 403, 429)):
                limit = 0  # v2: never wait on a refusing host; it is skipped and the run moves on
                browser = bool(headers and "Mozilla" in (headers.get("User-Agent") or ""))
                # a plain 403 leaves room for the caller's single browser-like retry (no wait); a 401, a 429, or a
                # 403 to that retry marks the host unavailable for the rest of the run
                if not throttled and (status != 403 or browser):
                    self.mark_unavailable(host, status, purpose, note=f"refused (HTTP {status}); skipped for the run")
            if (throttled or status in (502, 503, 504)) and attempt < limit:
                attempt += 1
                wait = self._backoff(attempt, self.last_headers.get("Retry-After"))
                self.log("NOTE", url, status, 0, "", f"backing off {wait:.0f}s (attempt {attempt}) {purpose}")
                self.sleep(wait)
                continue
            if throttled:
                self.mark_unavailable(host, status, purpose)
                resp = Response(final, 429 if status < 400 else status, ctype, body)
                return resp
            if status < 400:
                try:  # the host answered: it is no longer unavailable
                    (self.case.meta.get("unavailable_sources") or {}).pop(host, None)
                except AttributeError:
                    pass
            break
        resp = Response(final, status, ctype, body)
        if final != url:
            try:
                check_url(final)
            except GuardrailError as e:
                self.log("GET", final, "REFUSED", 0, "", f"redirect: {e}")
                raise
        if status >= 400:
            return resp
        if self.parse_recorded:  # R5: parse what the tape keeps, so live == replay byte for byte
            rec, ct2 = self.recorded_form(body, ctype)
            if rec is not None:
                body, ctype = rec, ct2
                resp = Response(final, status, ctype, body)
        replayed_pdf = ctype == PDF_TEXT_CTYPE  # a replay tape's PDF: the text layer the live run read
        is_pdf = replayed_pdf or "pdf" in ctype.lower() or body[:5] == b"%PDF-"
        is_html = not is_pdf and ("html" in ctype or body[:200].lstrip().lower().startswith((b"<!doctype html", b"<html")))
        decoded = body.decode(_charset(ctype), errors="replace") if not is_pdf else ""
        main = ""
        if is_pdf:  # court filings, affidavits, press releases: text layer only (scanned pages give none)
            resp.text = body.decode("utf-8", errors="replace") if replayed_pdf else pdf_text(body)
            resp.title = urllib.parse.unquote(urllib.parse.urlparse(final).path.rsplit("/", 1)[-1])
            resp.meta = {"_extract": "pdf text layer" if resp.text.strip() else "pdf without a text layer",
                         "file_type": "pdf"}
        elif is_html:
            resp.text, resp.title, resp.links, resp.meta = html_to_text(decoded, final)
            resp.images = resp.meta.pop("_images", [])
            try:  # main article text (trafilatura, Apache-2.0) gives cleaner claims than the whole page
                if not self.use_trafilatura:
                    raise ImportError("trafilatura switched off")
                import trafilatura
                main = trafilatura.extract(decoded, include_comments=False, include_tables=False) or ""
            except Exception:
                main = ""
        else:
            resp.text = decoded
        if store:
            resp.raw = self.store_raw(final, resp.text, sha, ctype, resp.title, main)
            if is_html:
                resp.raw["html_file"] = self.store_html(sha, decoded)
        return resp

    def thread_deadline(self, t: float | None) -> None:
        """Give the calling thread its own deadline (a discovery producer that overruns stays refused even after the
        run's deadline moves on to the read phase)."""
        self._tl.deadline = t

    def current_deadline(self) -> float | None:
        t = getattr(self._tl, "deadline", None)
        return t if t is not None else self.deadline

    def prefetch(self, url: str, purpose: str = "") -> int:
        """Fetch one page into the memo (parallel read lanes). Guardrails, robots.txt, per-host spacing, cooling
        and the deadline apply; nothing is parsed, logged as a page or taped here: get() does that later, in a
        fixed order, so the run stays deterministic. Returns the HTTP status (0 = not fetched)."""
        try:
            check_url(url)
        except GuardrailError:
            return 0
        dl = self.current_deadline()
        if self.offline or (dl is not None and time.monotonic() > dl):
            return 0
        if url in self.memo or not self.robots_allows(url):
            return 0
        host = urllib.parse.urlparse(url).hostname or ""
        if self.cooling(host):
            return 0
        self._wait(host)
        try:
            res = self._raw_get(url)
        except Exception as e:  # kept: get() raises it in order, exactly as a live fetch would
            self.memo[url] = e
            return 0
        self.memo[url] = res
        if self.fast_fail and (is_challenge(res[0], res[2], host) or res[0] in (401, 429)):
            # (a 403 is not marked here: the analysis may still make its one browser-like retry, as get() allows)
            self.mark_unavailable(host, res[0], purpose, note=f"refused (HTTP {res[0]}); skipped for the run")
        return res[0]

    def store_html(self, sha: str, html: str) -> str:
        """A redacted, compressed copy of the page's HTML (script bodies emptied), so a live case can be replayed
        offline (tools/check_watts.py --replay) and saved as a test fixture (tools/save_fixtures.py)."""
        try:
            d = self.case.raw_dir / "html"
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{sha[:12]}.html.gz"
            if not path.exists():
                path.write_bytes(gzip.compress(redact_html(self.case, html).encode("utf-8")))
            return f"raw/html/{path.name}"
        except OSError:
            return ""

    def store_raw(self, url: str, text: str, sha: str, ctype: str = "", title: str = "", main: str = "") -> dict:
        clean = self.case.clean(text, url)
        main_clean = self.case.clean(main, url) if main else ""
        if main_clean:
            clean = clean + "\n\n=== MAIN ARTICLE TEXT ===\n" + main_clean
        fetched = now_iso()
        stored_sha = hashlib.sha256(clean.encode()).hexdigest()
        name = f"{fetched.replace(':', '').replace('-', '')}-{sha[:12]}.txt"
        path = self.case.raw_dir / name
        if not path.exists():
            header = (f"URL: {url}\nTITLE: {title}\nFETCHED_AT: {fetched}\nCONTENT_TYPE: {ctype}\n"
                      f"SHA256_ORIGINAL: {sha}\nSHA256_STORED_REDACTED: {stored_sha}\n"
                      f"NOTE: personal phone numbers, emails, home addresses and protected names are "
                      f"redacted before storage.\n---\n")
            safe_append(path, header + clean)
        return {"raw_file": f"raw/{name}", "sha256": sha, "fetched_at": fetched, "text": clean, "main": main_clean}


def pdf_text(body: bytes, max_pages: int = 80) -> str:
    """The text layer of a PDF: pypdf if installed, else the pdftotext tool if present, else ''. No OCR."""
    try:
        import io
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(body))
        return "\n".join((pg.extract_text() or "") for pg in reader.pages[:max_pages])
    except ImportError:
        pass
    except Exception:
        return ""
    import shutil
    import subprocess
    exe = shutil.which("pdftotext")
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "-l", str(max_pages), "-enc", "UTF-8", "-", "-"], input=body,
                             capture_output=True, timeout=60)
        return out.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def _charset(ctype: str) -> str:
    m = re.search(r"charset=([\w-]+)", ctype or "", re.I)
    return m.group(1) if m else "utf-8"
