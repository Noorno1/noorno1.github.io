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


# navigation, "read more", related-story and teaser blocks: never part of the article (their headlines are not facts)
NAV_TAGS = {"nav", "aside", "footer", "form", "button", "select"}
NAV_ATTR = re.compile(r"(?i)(?:^|[\s_-])(?:related|read-?more|recommend\w*|teaser\w*|sidebar|trending|more-?(?:stories|news|from|on)|"
                      r"promo\w*|newsletter|outbrain|taboola|most-?(?:read|popular|viewed)|also-?(?:like|read)|you-?may|"
                      r"breadcrumbs?|share|social|nav\w*|menu|footer|header-?nav|top-?stories|latest-?(?:news|stories)|"
                      r"widget|carousel|rail|ad-?slot|advert\w*|subscribe|paywall|comments?)(?:$|[\s_-])")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Extractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "template", "iframe"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section",
             "article", "header", "footer", "blockquote", "pre", "td", "dd", "dt"}

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.parts, self.links, self.meta, self.images = base, [], [], {}, []
        self._skip, self._title, self.title, self._a = 0, False, "", None
        self._nav: list[list] = []  # [tag, depth] of an open navigation / related block

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP and tag != "head":
            self._skip += 1
        if tag not in VOID:
            if tag in NAV_TAGS or (tag not in ("html", "body", "article", "main")
                                   and NAV_ATTR.search(f"{a.get('class') or ''} {a.get('id') or ''} {a.get('role') or ''} "
                                                       f"{a.get('aria-label') or ''}".replace("navigation", "nav"))):
                self._nav.append([tag, 1, []])
            elif self._nav and self._nav[-1][0] == tag:
                self._nav[-1][1] += 1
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
        if tag in self.BLOCK:
            self._out().append("\n")

    def _out(self) -> list:
        return self._nav[-1][2] if self._nav else self.parts

    def handle_endtag(self, tag):
        if tag in self.SKIP and tag != "head" and self._skip:
            self._skip -= 1
        if tag in self.BLOCK:
            self._out().append("\n")
        if self._nav and self._nav[-1][0] == tag:
            self._nav[-1][1] -= 1
            if self._nav[-1][1] <= 0:
                closed = self._nav.pop()
                self._close_nav(closed[0], closed[2])
        if tag == "title":
            self._title = False
        if tag == "a" and self._a:
            self.links.append((self._a[0], self._a[1].strip()[:120]))
            self._a = None

    def handle_data(self, data):
        if self._title:
            self.title += data
            return
        if self._skip:
            return
        if self._a is not None:
            self._a[1] += data
        self._out().append(data)  # inside a flagged block: held back, decided when the block closes

    def _close_nav(self, tag: str, buf: list):
        """A class/id-flagged block (e.g. 'layout has-sidebar') can wrap the article itself: keep it when it is
        long prose; drop headline lists, menus and teasers. <nav>/<aside>/<footer> are always dropped."""
        txt = "".join(buf)
        if tag in NAV_TAGS:
            return
        prose = [x for x in re.split(r"(?<=[.!?])\s+", " ".join(txt.split())) if len(x) > 80]
        if len(txt) > 1200 and len(prose) >= 3:
            self._out().append("\n" + txt + "\n")
        if self._a is not None:
            self._a[1] += data

    def text(self) -> str:
        t = "".join(self.parts)
        t = re.sub(r"[ \t\r\f\v]+", " ", t)
        t = re.sub(r"\n\s*\n+", "\n\n", t)
        return t.strip()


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
        self.sleep = time.sleep
        self.unavailable: dict[str, dict] = {}   # host -> {status, purpose, at}
        self._cool: dict[str, float] = {}        # host -> monotonic time until which it is skipped
        self.last_headers: dict = {}
        self.last_blocked_status = None
        ctx = ssl.create_default_context()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(context=ctx))
        if not self.log_path.exists():
            safe_append(self.log_path, "timestamp\tmethod\tstatus\tbytes\tsha256\turl\tnote")

    # ---------------------------------------------------------------- logging
    def log(self, method, url, status, nbytes=0, sha="", note=""):
        safe_append(self.log_path, "\t".join(str(x) for x in
                    (now_iso(), method, status, nbytes, sha[:16], url, note.replace("\t", " "))))

    # ---------------------------------------------------------------- politeness
    def _wait(self, host: str):
        gap = HOST_INTERVALS.get(host, config.DEFAULT_MIN_INTERVAL)
        with self._lock:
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
        if not self.robots_allows(url):
            unreachable = self._robots.get(f"{urllib.parse.urlparse(url).scheme}://{urllib.parse.urlparse(url).netloc}", 0) is None
            self.log("GET", url, "ROBOTS", 0, "", ("host unreachable / robots.txt unavailable, not fetched "
                                                   if unreachable else "disallowed by robots.txt ") + purpose)
            raise FetchRefused(f"robots.txt disallows {url}")
        host = urllib.parse.urlparse(url).hostname or ""
        if self.cooling(host):
            self.log("GET", url, "SKIP", 0, "", f"host unavailable (cooling down after repeated refusals) {purpose}")
            raise FetchRefused(f"{host} is unavailable for now (rate-limited)")
        attempt = 0
        while True:
            self._wait(host)
            try:
                status, ctype, body, final = self._raw_get(url, headers)
            except Exception as e:
                self.log("GET", url, "ERR", 0, "", f"{type(e).__name__}: {e} {purpose}")
                self.errors += 1
                if attempt < retries:
                    attempt += 1
                    self.sleep(3 * attempt)
                    continue
                raise
            sha = hashlib.sha256(body).hexdigest()
            self.log("GET", url, status, len(body), sha, purpose)
            self.count += 1
            throttled = is_challenge(status, body, host)
            limit = max(retries, 3) if throttled and retries > 0 else retries  # retries=0 (probes): no waiting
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
        is_html = "html" in ctype or body[:200].lstrip().lower().startswith((b"<!doctype html", b"<html"))
        decoded = body.decode(_charset(ctype), errors="replace")
        main = ""
        if is_html:
            resp.text, resp.title, resp.links, resp.meta = html_to_text(decoded, final)
            resp.images = resp.meta.pop("_images", [])
            try:  # main article text (trafilatura, Apache-2.0) gives cleaner claims than the whole page
                import trafilatura
                main = trafilatura.extract(decoded, include_comments=False, include_tables=False) or ""
            except Exception:
                main = ""
        else:
            resp.text = decoded
        if store:
            resp.raw = self.store_raw(final, resp.text, sha, ctype, resp.title, main)
        return resp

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


def _charset(ctype: str) -> str:
    m = re.search(r"charset=([\w-]+)", ctype or "", re.I)
    return m.group(1) if m else "utf-8"
