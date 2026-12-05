"""Regression tests for discovery: 202/429 backoff, source-unavailable notes, the news fallback,
the Wikipedia seed (identity-checked, disambiguation), Google News links and state links. Offline:
the fetcher's transport is replaced by a fake."""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import discover  # noqa: E402
import report  # noqa: E402
import sources  # noqa: E402
from llm import LLM  # noqa: E402
from net import Fetcher  # noqa: E402
from store import Case  # noqa: E402


def watts(tmp: Path) -> Case:
    return Case.create("Christopher Watts", "crime", case_name="Watts family murders", role="convicted",
                       aliases=["Chris Watts"], dob="1985-05-16", location="Frederick, Colorado", base=tmp,
                       slug="watts")


class FakeNet:
    """Replaces Fetcher._raw_get: routes by substring of the URL to a list of (status, body, headers)."""

    def __init__(self, routes: dict):
        self.routes = {k: list(v) for k, v in routes.items()}
        self.calls: list[str] = []

    def __call__(self, url, headers=None, timeout=None):
        self.calls.append(url)
        for key, seq in self.routes.items():
            if key in url:
                status, body, hdrs = seq.pop(0) if len(seq) > 1 else seq[0]
                return status, hdrs.get("Content-Type", "text/html"), body, url
        return 404, "text/html", b"", url


def fetcher(case, routes) -> tuple[Fetcher, FakeNet, list]:
    f = Fetcher(case)
    net = FakeNet(routes)
    sleeps = []
    f._raw_get = lambda url, headers=None, timeout=None: (
        setattr(f, "last_headers", next((h for k, seq in net.routes.items() if k in url for _, _, h in seq[:1]), {}))
        or net(url, headers, timeout))
    f.robots_allows = lambda url: True
    f.sleep = sleeps.append
    return f, net, sleeps


DDG_CHALLENGE = (202, b"<html><body><div class='anomaly-modal'>Unfortunately, bots use DuckDuckGo too.</div></body></html>", {})


class TestBackoff(unittest.TestCase):
    def setUp(self):
        self.c = watts(Path(tempfile.mkdtemp()))

    def test_429_backs_off_exponentially_honouring_retry_after(self):
        f, net, sleeps = fetcher(self.c, {"api.example.org": [
            (429, b"slow down", {"Retry-After": "30"}), (429, b"slow down", {}), (200, b"{}", {"Content-Type": "application/json"})]})
        r = f.get("https://api.example.org/x", store=False)
        self.assertEqual(r.status, 200)
        backoffs = [s for s in sleeps if s >= 10]
        self.assertEqual(backoffs, [30.0, 20.0])  # Retry-After honoured, then doubling
        self.assertNotIn("api.example.org", f.unavailable)

    def test_ddg_202_challenge_falls_back_and_is_reported(self):
        f, net, sleeps = fetcher(self.c, {"html.duckduckgo.com": [DDG_CHALLENGE]})
        self.assertEqual(sources.ddg_search(f, '"Christopher Watts"'), [])
        self.assertEqual(len([s for s in sleeps if s >= 10]), 3, "backs off before giving up")
        self.assertIn("html.duckduckgo.com", f.unavailable)
        self.assertFalse(sources.ddg_available(f))
        n = len(net.calls)
        self.assertEqual(sources.ddg_search(f, '"Chris Watts"'), [])
        self.assertEqual(len(net.calls), n, "a host that keeps refusing is skipped for the rest of the run")
        self.c.save()
        text = report.build(self.c)
        self.assertIn("Sources unavailable during this run", text)
        self.assertIn("html.duckduckgo.com", text)

    def test_gdelt_rate_limit_text_then_window(self):
        body = json.dumps({"articles": [{"url": "https://www.denverpost.com/2018/11/19/chris-watts-sentenced/",
                                         "title": "Chris Watts sentenced", "seendate": "20181119T000000Z"}]}).encode()
        f, net, sleeps = fetcher(self.c, {"api.gdeltproject.org": [
            (200, b"Please limit requests to one every 5 seconds", {}), (200, body, {"Content-Type": "application/json"})]})
        arts = sources.gdelt_articles(f, '"Chris Watts"', start="20170101")
        self.assertEqual(len(arts), 1)
        self.assertIn("startdatetime=20170101000000", net.calls[-1])
        self.assertTrue(any(s >= 10 for s in sleeps))

    def test_interpol_403_marks_unavailable(self):
        import records
        f, net, sleeps = fetcher(self.c, {"ws-public.interpol.int": [(403, b"Forbidden", {})]})
        self.assertEqual(records.interpol_red(self.c, f, LLM(enabled=False), "Christopher Watts", "L0001"), [])
        self.assertIn("ws-public.interpol.int", self.c.meta["unavailable_sources"])
        self.assertTrue(discover.unavailable_note(self.c))

    def test_probe_with_no_retries_does_not_wait(self):
        f, net, sleeps = fetcher(self.c, {"site.example": [(429, b"", {})]})
        f.get("https://site.example/u", store=False, retries=0)
        self.assertFalse([s for s in sleeps if s >= 10])


class TestFallback(unittest.TestCase):
    def setUp(self):
        self.c = watts(Path(tempfile.mkdtemp()))

    def test_news_fallback_when_ddg_challenged(self):
        art = "https://www.denverpost.com/2018/11/19/chris-watts-sentenced/"
        gid = base64.urlsafe_b64encode(b"\x08\x13\x22" + bytes([len(art)]) + art.encode()).decode().rstrip("=")
        rss = (f"<rss><channel><item><title>Chris Watts sentenced - The Denver Post</title>"
               f"<link>https://news.google.com/rss/articles/{gid}?oc=5</link><pubDate>Mon, 19 Nov 2018</pubDate>"
               f"<source url='https://www.denverpost.com'>The Denver Post</source></item></channel></rss>").encode()
        cdx = json.dumps([["timestamp", "original", "statuscode"],
                          ["20180816000000", "http://www.9news.com:80/article/news/local/chris-watts-arrest/73-1", "200"]]).encode()
        f, net, _ = fetcher(self.c, {"html.duckduckgo.com": [DDG_CHALLENGE], "news.google.com": [(200, rss, {})],
                                      "web.archive.org/cdx": [(200, cdx, {"Content-Type": "application/json"})],
                                      "api.gdeltproject.org": [(200, b'{"articles": []}', {"Content-Type": "application/json"})]})
        sources.ddg_search(f, "x")
        hits = discover.news(self.c, f, "L0001")
        urls = {h["url"] for h in hits}
        self.assertIn(art, urls, "Google News link decoded to the article")
        self.assertTrue(any("9news.com/article/news/local/chris-watts-arrest" in u for u in urls), urls)
        self.assertTrue(any("denverpost.com" in q for q in net.calls if "cdx" in q) or
                        any("url=denverpost.com" in q for q in net.calls), "in-state news sites searched first")
        self.assertTrue(any("q=%22Christopher+Watts%22+Frederick" in q for q in net.calls if "news.google" in q))

    def test_no_fallback_while_ddg_works(self):
        f, net, _ = fetcher(self.c, {})
        self.assertEqual(discover.news(self.c, f, "L0001"), [])
        self.assertFalse(net.calls)


FILLER = "<p>" + "This paragraph pads the page to a realistic length for the fetcher. " * 8 + "</p>"


def wiki_html(title: str, body: str, qid: str = "", refs=()) -> bytes:
    links = "".join(f'<a href="{r}">ref</a>' for r in refs)
    wd = f'<a href="https://www.wikidata.org/wiki/Special:EntityPage/{qid}">Wikidata item</a>' if qid else ""
    return f"<html><head><title>{title} - Wikipedia</title></head><body><p>{body}</p>{FILLER}{links}{wd}</body></html>".encode()


class TestWikipediaSeed(unittest.TestCase):
    def setUp(self):
        self.c = watts(Path(tempfile.mkdtemp()))

    def test_disambiguation_and_identity(self):
        dis = (b"<html><head><title>Chris Watts - Wikipedia</title></head><body><p>Chris Watts may refer to:</p>"
               b'<a href="https://en.wikipedia.org/wiki/Chris_Watts_(footballer)">Chris Watts (footballer)</a>'
               b'<a href="https://en.wikipedia.org/wiki/Watts_family_murders">Watts family murders</a></body></html>')
        good = wiki_html("Watts family murders", "Christopher Lee Watts (born May 16, 1985) murdered his family in "
                         "Frederick, Colorado. He was sentenced in Weld County District Court.", "Q56",
                         ["https://www.denverpost.com/2018/11/19/chris-watts-sentenced/",
                          "https://www.weldda.com/news/watts.pdf"])
        foot = wiki_html("Chris Watts (footballer)", "Christopher Watts (born 3 March 1972) is an English footballer.", "Q99")
        f, net, _ = fetcher(self.c, {"/wiki/Christopher_Watts": [(404, b"", {})], "/wiki/Chris_Watts_(footballer)": [(200, foot, {})],
                                      "/wiki/Chris_Watts": [(200, dis, {})], "/wiki/Watts_family_murders": [(200, good, {})]})
        res = discover.wikipedia(self.c, f, LLM(enabled=False), "L0001", found_by="record:wikipedia")
        self.assertEqual([p.source_url for p in res["pages"]], ["https://en.wikipedia.org/wiki/Watts_family_murders"])
        self.assertEqual(res["qids"], ["Q56"], "the namesake's QID is never used")
        self.assertIn("identity=matched", res["pages"][0].notes)
        refs = {r.source_url for r in res["refs"]}
        self.assertIn("https://www.denverpost.com/2018/11/19/chris-watts-sentenced/", refs)
        self.assertFalse([l for l in self.c.leads.values() if "footballer" in l.summary])

    def test_cited_reference_corroborates_article(self):
        good = wiki_html("Watts family murders", "Christopher Lee Watts (born May 16, 1985) of Frederick, Colorado.",
                         refs=["https://www.denverpost.com/2018/11/19/chris-watts-sentenced/"])
        dp = b"<html><head><title>Chris Watts sentenced</title></head><body><p>Chris Watts, 33, of Frederick was " \
             b"sentenced on Nov. 19, 2018 to life.</p>" + FILLER.encode() + b"</body></html>"
        f, net, _ = fetcher(self.c, {"/wiki/Watts_family_murders": [(200, good, {})], "denverpost.com": [(200, dp, {})]})
        res = discover.wikipedia(self.c, f, LLM(enabled=False), "L0001", found_by="record:wikipedia")
        from ingest import ingest_url
        ref = res["refs"][0]
        ingest_url(self.c, f, LLM(enabled=False), ref.source_url, ref.lead_id, "expand:record:wikipedia:ref",
                   lead_type=ref.type, into=ref)
        self.c.recompute_statuses()
        self.assertEqual(ref.status, "verified")
        doc = res["pages"][0]
        self.assertNotEqual(doc.status, "verified")  # Wikipedia alone is T3
        self.assertEqual(discover.corroborate_cited(self.c), 1)
        self.c.recompute_statuses()
        self.assertEqual(doc.status, "verified")


class TestLinks(unittest.TestCase):
    def test_gnews_decode(self):
        art = "https://www.denverpost.com/2018/x/"
        gid = base64.urlsafe_b64encode(b"\x08\x13\x22\x20" + art.encode() + b"\xd2\x01\x00").decode().rstrip("=")
        self.assertEqual(discover.decode_gnews(f"https://news.google.com/rss/articles/{gid}?oc=5"), art)
        self.assertEqual(discover.decode_gnews("https://news.google.com/rss/articles/AU_yqLNotDecodable"), "")

    def test_state_links_colorado(self):
        c = watts(Path(tempfile.mkdtemp()))
        leads = discover.state_links(c, "L0001")
        urls = {l.source_url for l in leads}
        self.assertIn("https://www.doc.state.co.us/oss/", urls)
        self.assertIn("https://vinelink.vineapps.com/", urls)
        self.assertTrue(all(l.found_by == "records:links" for l in leads))


if __name__ == "__main__":
    unittest.main(verbosity=2)
