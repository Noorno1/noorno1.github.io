"""Retest 3, problem 1: the navigation filter swallowed the article on real pages (NZ Herald and CBS News 0 chars,
Denver7 22 chars), so the live run verified nothing.

tests/fixtures/pages/ holds reconstructed pages (structure modelled on each site, text written for the test) that
reproduce the failure: wrapper classes matching share / social / comments / paywall / subscribe / nav*, a <form>
around the page, unbalanced tags, an unterminated <iframe>. tests/fixtures/live/ holds real pages saved from a live
case with tools/save_fixtures.py (redacted HTML); every page there is checked the same way."""
from __future__ import annotations

import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ingest  # noqa: E402
import net  # noqa: E402
from llm import LLM  # noqa: E402
from net import Fetcher, html_to_text, nav_token  # noqa: E402
from store import Case  # noqa: E402

PAGES = ROOT / "tests" / "fixtures" / "pages"
LIVE = ROOT / "tests" / "fixtures" / "live"
PARA = ("Christopher Watts was sentenced on November 19, 2018 in Weld County District Court to five life sentences "
        "without the possibility of parole, the court said in a statement. ")


def read(p: Path) -> str:
    data = p.read_bytes()
    return (gzip.decompress(data) if p.suffix == ".gz" else data).decode("utf-8", errors="replace")


class TestRealSitePages(unittest.TestCase):
    def check(self, path: Path):
        text, title, links, meta = html_to_text(read(path), "https://example.org/")
        self.assertGreater(len(text), 3000, f"{path.name}: {len(text)} chars ({meta.get('_extract')})")
        self.assertIn("Watts", text, path.name)
        return text, meta

    def test_reconstructed_pages(self):
        names = {p.name for p in PAGES.glob("*.html")}
        self.assertTrue({"nzherald.html", "cbsnews.html", "thedenverchannel.html", "people.html",
                         "news24.html"} <= names, names)
        for p in sorted(PAGES.glob("*.html")):
            with self.subTest(page=p.name):
                text, meta = self.check(p)
                self.assertEqual(meta["_extract"], "filtered", p.name)  # no fallback needed
                self.assertNotIn("headline number", text, p.name)       # the related-stories list is dropped
                self.assertNotIn("Section 3", text, p.name)             # the menus are dropped

    def test_saved_live_pages(self):
        pages = sorted(LIVE.glob("*.html.gz")) if LIVE.exists() else []
        if not pages:
            self.skipTest("no saved live pages yet: run tools/save_fixtures.py on a live case folder")
        for p in pages:
            with self.subTest(page=p.name):
                self.check(p)


class TestNavigationFilter(unittest.TestCase):
    def test_whole_class_tokens_only(self):
        for t in ("share", "share-bar", "social-share", "c-social-share", "related-stories", "readmore", "read-more",
                  "most-read", "comments", "paywall", "subscribe", "nav", "navbar", "site-nav", "sidebar",
                  "newsletter-signup", "ad-slot", "you-may-like", "recirc-section", "socialShare"):
            self.assertTrue(nav_token(t), t)
        for t in ("article-body", "article__body", "content__body", "RichTextArticleBody", "comments-enabled",
                  "ArticlePage-socialShare-x1", "story", "layout", "page__main", "has-sidebar-and-more-stuff-x",
                  "paywall-free-article-text"):
            self.assertFalse(nav_token(t), t)

    def test_flagged_wrapper_holding_the_article_is_kept(self):
        for wrapper in ('<div class="share">', '<div class="paywall">', '<div id="comments">', '<form>',
                        '<div class="site-nav">', '<div role="navigation">'):
            html = f"<html><body>{wrapper}<article><p>{PARA * 2}</p></article></div></body></html>"
            with self.subTest(wrapper=wrapper):
                self.assertIn("Weld County District Court", html_to_text(html)[0])
            html = f"<html><body>{wrapper}<p>{PARA * 8}</p></div></body></html>"  # > 600 chars of paragraph text
            with self.subTest(wrapper=wrapper, kind="prose"):
                self.assertIn("Weld County District Court", html_to_text(html)[0])

    def test_leaf_share_bar_and_related_list_are_dropped(self):
        html = (f"<html><body><article><p>{PARA * 3}</p><div class='share-bar'><a href='/fb'>Share on Facebook</a>"
                "</div><div class='related-stories'><ul><li><a href='/x'>Chris Watts wanted in Texas</a></li></ul></div>"
                "</article></body></html>")
        text = html_to_text(html)[0]
        self.assertNotIn("Share on Facebook", text)
        self.assertNotIn("wanted in Texas", text)

    def test_depth_recovers_after_unclosed_and_stray_tags(self):
        html = (f"<html><body><div class='share-tools'><div class='x'><span>Share</span></div>"  # outer div never closed
                f"<div class='content'><p>{PARA}<p>{PARA}<p>{PARA}</div></div></div></div></span>"
                f"<p>{PARA}</p></body></html>")
        self.assertGreaterEqual(html_to_text(html)[0].count("Weld County"), 4)

    def test_unterminated_iframe_does_not_swallow_the_page(self):
        html = f"<html><body><div><iframe src='https://x.example/'></div><p>{PARA * 4}</p></body></html>"
        self.assertIn("Weld County District Court", html_to_text(html)[0])

    def test_fallback_to_unfiltered_paragraphs(self):
        # every paragraph in its own small "promo" block: the filter alone would leave nothing
        html = "<html><body>" + "".join(f"<div class='promo-block'><p>{PARA}</p></div>" for _ in range(40)) + \
               "</body></html>"
        text, _, _, meta = html_to_text(html)
        self.assertGreater(len(text), 3000)
        self.assertTrue(meta["_extract"].startswith("fallback: unfiltered paragraphs"), meta["_extract"])

    def test_fallback_to_json_ld_article_body(self):
        body = json.dumps({"@type": "NewsArticle", "articleBody": PARA * 6})
        html = f'<html><head><script type="application/ld+json">{body}</script></head><body><nav>Menu</nav></body></html>'
        text, _, _, meta = html_to_text(html)
        self.assertIn("Weld County District Court", text)
        self.assertEqual(meta["_extract"], "fallback: JSON-LD articleBody")

    def test_links_still_collected_from_dropped_blocks(self):
        html = f"<html><body><p>{PARA}</p><nav><a href='/a'>A</a></nav><aside><a href='/b'>B</a></aside></body></html>"
        self.assertEqual(len(html_to_text(html, "https://x.org/")[2]), 2)


def fetcher(case, body: bytes, status: int = 200):
    def raw_get(url, headers=None, timeout=None):
        if "archive.org/wayback/available" in url:
            return 200, "application/json", json.dumps({"archived_snapshots": {}}).encode(), url
        return status, "text/html", body, url
    f = Fetcher(case)
    f._raw_get = raw_get
    f.robots_allows = lambda u: True
    f.sleep = lambda s: None
    return f


class TestShortPageIsNotBlocked(unittest.TestCase):
    def setUp(self):
        self.c = Case.create("Christopher Watts", "crime", aliases=["Chris Watts"], dob="1985-05-16",
                             location="Frederick, Colorado", base=Path(tempfile.mkdtemp()), slug="w")

    def test_http_200_with_little_text_is_extractor_empty_not_blocked(self):
        f = fetcher(self.c, b"<html><body><div id='app'></div><p>Chris Watts video</p></body></html>")
        r, how = ingest.fetch_with_archive(f, "https://www.news24.com/watts-plea")
        self.assertEqual(how, "live-short")
        self.assertIn("extractor returned no text", r.meta["extract_note"])
        root = min(self.c.leads)
        st = ingest.ingest_url(self.c, f, LLM(enabled=False), "https://www.news24.com/watts-plea", root, "record:test")
        doc = st["doc"]
        self.assertNotEqual(doc.status, "dead")
        self.assertNotIn(ingest.BLOCKED_NOTE, doc.notes)
        self.assertIn("extractor returned no text", doc.notes)

    def test_real_page_body_is_used(self):
        f = fetcher(self.c, (PAGES / "cbsnews.html").read_bytes())
        r, how = ingest.fetch_with_archive(f, "https://www.cbsnews.com/news/chris-watts-pleads-guilty/")
        self.assertEqual(how, "live")
        self.assertGreater(len(r.text), 3000)

    def test_redacted_html_copy_is_stored_for_replay(self):
        self.c.add_person("Jane Witness", "witness", redact_as="[witness]")
        html = (f"<html><head><title>T</title><script>var secret = 1;</script></head><body><p>{PARA}</p>"
                "<p>Jane Witness said so. Call 303-555-0147.</p></body></html>").encode()
        f = fetcher(self.c, html)
        r = f.get("https://www.denverpost.com/story")
        stored = self.c.dir / r.raw["html_file"]
        page = gzip.decompress(stored.read_bytes()).decode()
        self.assertIn("<p>", page)
        self.assertNotIn("Jane Witness", page)
        self.assertNotIn("303-555-0147", page)
        self.assertNotIn("secret", page)
        self.assertIn("Weld County District Court", html_to_text(page)[0])


    def test_save_fixtures_copies_the_stored_page(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import save_fixtures
        f = fetcher(self.c, (PAGES / "people.html").read_bytes())
        f.get("https://people.com/crime/chris-watts-prison/")
        out = Path(tempfile.mkdtemp())
        orig = save_fixtures.OUT
        save_fixtures.OUT = out
        self.addCleanup(setattr, save_fixtures, "OUT", orig)
        saved = save_fixtures.from_case(self.c.dir, ["people.com", "cbsnews.com"])
        self.assertEqual([p.name for p in saved], ["people.com.html.gz"])
        self.assertGreater(len(html_to_text(read(saved[0]))[0]), 3000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
