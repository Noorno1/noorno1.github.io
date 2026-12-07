"""Bug 4: live pages (L0057 Coloradoan sentencing story, L0035, L0040) were marked dead on 402/403/406.
Only 404/410 mean dead; refusals are "blocked/paywalled – retry" (browser-like retry, then archive.org).
Bug 7: the Nov 6 2018 plea (L0017) and the date of birth (L0020) were stated by several reputable sources but
left open. Two or more independent reputable sources agreeing (one identity-matched) verify the fact as Tier 2."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import identity  # noqa: E402
import ingest  # noqa: E402
import report  # noqa: E402
from llm import LLM  # noqa: E402
from net import Fetcher  # noqa: E402
from store import Case  # noqa: E402

BODY = ("<html><head><title>Chris Watts sentenced</title></head><body><article><p>" +
        "Chris Watts was sentenced on Nov. 19, 2018 to life in prison in Weld County District Court. " * 8 +
        "</p></article></body></html>").encode()
NO_ARCHIVE = json.dumps({"archived_snapshots": {}}).encode()


def fetcher(case, routes):
    """routes: url fragment -> (status for the LeadChain UA, status for a browser UA)."""
    seen = []

    def raw_get(url, headers=None, timeout=None):
        browser = bool(headers and "Mozilla" in headers.get("User-Agent", ""))
        seen.append((url, browser))
        if "archive.org/wayback/available" in url:
            for k, v in routes.items():
                if k.startswith("wayback:") and k[8:] in url:
                    return 200, "application/json", json.dumps({"archived_snapshots": {"closest": {
                        "available": True, "url": v, "timestamp": "20181120000000", "status": "200"}}}).encode(), url
            return 200, "application/json", NO_ARCHIVE, url
        for k, v in routes.items():
            if not k.startswith("wayback:") and k in url:
                st = v[1] if browser else v[0]
                return st, "text/html", (BODY if st < 400 else b"<html>refused</html>"), url
        return 404, "text/html", b"", url
    f = Fetcher(case)
    f._raw_get = raw_get
    f.robots_allows = lambda u: True
    f.sleep = lambda s: None
    f.seen = seen
    return f


class TestBlockedIsNotDead(unittest.TestCase):
    def setUp(self):
        self.c = Case.create("Christopher Watts", "crime", dob="1985-05-16", location="Frederick, Colorado",
                             base=Path(tempfile.mkdtemp()), slug="w")

    def test_L0057_coloradoan_403_then_browser_retry_succeeds(self):
        url = "https://www.coloradoan.com/story/news/2018/11/19/chris-watts-sentencing/"
        f = fetcher(self.c, {"coloradoan.com": (403, 200)})
        r, how = ingest.fetch_with_archive(f, url)
        self.assertEqual(how, "live")
        self.assertTrue(any(b for u, b in f.seen if "coloradoan" in u), "retried with a browser-like user agent")

    def test_L0035_402_paywall_falls_back_to_archive(self):
        url = "https://www.cbsnews.com/news/chris-watts-plea/"
        f = fetcher(self.c, {"web.archive.org/web/": (200, 200), "cbsnews.com": (402, 402),
                             "wayback:cbsnews.com": "https://web.archive.org/web/20181120000000/archived-copy"})
        r, how = ingest.fetch_with_archive(f, url)
        self.assertEqual(how, "wayback")

    def test_L0040_406_with_no_archive_stays_open_for_retry(self):
        url = "https://kdvr.com/news/local/chris-watts-case/"
        f = fetcher(self.c, {"kdvr.com": (406, 406)})
        st = ingest.ingest_url(self.c, f, LLM(enabled=False), url, "L0001", "record:ddg", title_hint="KDVR story")
        doc = st["doc"]
        self.assertEqual(st["how"], "blocked")
        self.assertNotEqual(doc.status, "dead")
        self.assertIn("blocked/paywalled – retry", doc.notes)
        self.assertIn("HTTP 406", doc.notes)
        self.c.recompute_statuses()
        self.assertNotEqual(doc.status, "dead")
        self.assertIn(doc.lead_id, report.build(self.c).split("## Blocked or paywalled – retry")[1])

    def test_429_people_is_blocked(self):
        f = fetcher(self.c, {"people.com": (429, 429)})
        self.assertEqual(ingest.fetch_with_archive(f, "https://people.com/crime/chris-watts/")[1], "blocked")

    def test_404_and_410_are_dead(self):
        for url, code in (("https://nationalpost.com/news/watts", 404), ("https://heavy.com/news/watts", 410)):
            f = fetcher(self.c, {url.split("/")[2]: (code, code)})
            st = ingest.ingest_url(self.c, f, LLM(enabled=False), url, "L0001", "record:ddg")
            self.assertEqual(st["how"], "gone", url)
            self.assertEqual(st["doc"].status, "dead", url)


def raw(c, name, url, text):
    (c.raw_dir / name).write_text(f"URL: {url}\n---\n{text}", encoding="utf-8")
    return {"raw_file": f"raw/{name}", "sha256": (name * 64)[:64], "fetched_at": "2026-12-01T00:00:00Z"}


class TestAgreementVerifies(unittest.TestCase):
    def setUp(self):
        self.c = Case.create("Christopher Watts", "crime", aliases=["Chris Watts"], dob="1985-05-16",
                             location="Frederick, Colorado", base=Path(tempfile.mkdtemp()), slug="w")
        c = self.c
        # an identity-matched page (date of birth + Frederick)
        self.wiki_url = "https://www.denverpost.com/2018/11/19/watts-profile/"
        wt = ("Christopher Lee Watts (born May 16, 1985) of Frederick pleaded guilty on November 6, 2018 to "
              "murdering his family.")
        self.matched = c.add_lead("document", "Denver Post profile", ["L0001"], source_url=self.wiki_url,
                                  found_by="record:ddg",
                                  notes=identity.note(*identity.page_verdict(identity.subject_identifiers(c), wt)))
        c.add_evidence(self.matched.lead_id, self.wiki_url, "source", raw(c, "dp.txt", self.wiki_url, wt))
        # a page that is only a possible match (name only), carrying the same fact (L0017)
        self.cbs = "https://www.cbsnews.com/news/chris-watts-plea/"
        ct = "Chris Watts pleaded guilty on November 6, 2018 to murdering his family, prosecutors said."
        self.page = c.add_lead("document", "CBS News", ["L0001"], source_url=self.cbs, found_by="record:ddg",
                               notes=identity.note(*identity.page_verdict(identity.subject_identifiers(c), ct)))
        c.add_evidence(self.page.lead_id, self.cbs, "source", raw(c, "cbs.txt", self.cbs, ct))
        self.L0017 = c.add_lead("claim", ct, [self.page.lead_id], source_url=self.cbs, found_by="record:ddg")
        c.add_evidence(self.L0017.lead_id, self.cbs, "source", raw(c, "cbs.txt", self.cbs, ct))

    def test_L0017_plea_verified_by_agreement(self):
        c = self.c
        c.recompute_statuses()
        self.assertEqual(identity.parse_note(self.page.notes), "namesake?")
        self.assertNotEqual(self.L0017.status, "verified")  # one source only
        ingest.corroborate_all(c)
        c.recompute_statuses()
        self.assertEqual(self.L0017.status, "verified")
        self.assertIn("verified by agreement", self.L0017.notes)
        self.assertTrue(report.is_fact(self.L0017))
        ok, basis = c.verification_basis(self.L0017)
        self.assertTrue(ok)
        self.assertIn("Tier 2 by agreement", basis)

    def test_L0020_dob_from_t3_promoted_to_tier2(self):
        c = self.c
        url = "https://murderpedia.org/male.W/w/watts-chris.htm"
        txt = "Christopher Lee Watts pleaded guilty on November 6, 2018 to murdering his family."
        p = c.add_lead("document", "Murderpedia", ["L0001"], source_url=url, found_by="record:ddg",
                       notes=identity.note(*identity.page_verdict(identity.subject_identifiers(c), txt)))
        c.add_evidence(p.lead_id, url, "source", raw(c, "mp.txt", url, txt))
        L0020 = c.add_lead("claim", txt, [p.lead_id], source_url=url, found_by="record:ddg")
        c.add_evidence(L0020.lead_id, url, "source", raw(c, "mp.txt", url, txt))
        ingest.corroborate_all(c)
        c.recompute_statuses()
        self.assertEqual(L0020.status, "verified")
        self.assertEqual(L0020.source_tier, "T2")
        self.assertIn("tier=T2 by agreement", L0020.notes)

    def test_no_matched_source_no_promotion(self):
        c = self.c
        c.leads[self.matched.lead_id].notes = "identity=namesake? (full name, name only)"
        ingest.corroborate_all(c)
        c.recompute_statuses()
        self.assertNotEqual(self.L0017.status, "verified")

    def test_rejected_page_never_counts(self):
        c = self.c
        c.leads[self.matched.lead_id].notes = "identity=mismatch (full name, born 1962, not 1985)"
        ingest.corroborate_all(c)
        c.recompute_statuses()
        self.assertNotEqual(self.L0017.status, "verified")

    def test_news_page_promoted_when_two_of_its_facts_agree(self):
        c = self.c
        ct2 = "Chris Watts was sentenced on November 19, 2018 in Weld County District Court to life in prison."
        dp2 = self.wiki_url
        # the matched page states the second fact too
        (c.raw_dir / "dp.txt").write_text(f"URL: {dp2}\n---\nChristopher Lee Watts (born May 16, 1985) of Frederick "
                                          "pleaded guilty on November 6, 2018 to murdering his family. Christopher "
                                          "Watts was sentenced on November 19, 2018 in Weld County District Court to "
                                          "life in prison.", encoding="utf-8")
        cl2 = c.add_lead("claim", ct2, [self.page.lead_id], source_url=self.cbs, found_by="record:ddg")
        c.add_evidence(cl2.lead_id, self.cbs, "source", raw(c, "cbs2.txt", self.cbs, ct2))
        ingest.corroborate_all(c)
        c.recompute_statuses()
        self.assertEqual(cl2.status, "verified")
        self.assertEqual(self.page.status, "verified")
        self.assertIn("verified by agreement", self.page.notes)

    def test_publisher_social_account_stays_open(self):
        """Agreement verifies claims and news pages only: a publisher's social account stays open."""
        c = self.c
        url = "https://x.com/CBSNews"
        acc = c.add_lead("account", "CBS News on X (publisher account)", [self.page.lead_id], source_url=url,
                         found_by="record:ddg")
        c.add_evidence(acc.lead_id, self.cbs, "source", raw(c, "cbs.txt", self.cbs, "CBS News"))
        c.add_evidence(acc.lead_id, self.wiki_url, "corroboration", raw(c, "dp.txt", self.wiki_url, "Denver Post"))
        ingest.corroborate_all(c)
        c.recompute_statuses()
        self.assertEqual(acc.status, "open")
        self.assertEqual(c.verified_by_agreement(acc), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
