"""lc evidence, adapters: each adapter against its shape-modelled fixture (tests/evidence_sim.py; not real responses).

Every adapter goes through the shared Fetcher (robots.txt, rate limits, request log), keeps its own cache and
request budget, and reports a failure as "source unavailable, rerun later", never as "nothing found".
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import config  # noqa: E402
import evidence_sim as sim  # noqa: E402
from evidence import core  # noqa: E402
from evidence.agency import Agency, attachments  # noqa: E402
from evidence.archive import InternetArchive, licence_of  # noqa: E402
from evidence.base import kind_from_text  # noqa: E402
from evidence.courtlistener import CourtListener, licence_for  # noqa: E402
from evidence.muckrock import MuckRock  # noqa: E402
from evidence.mugshot import Mugshot  # noqa: E402
from evidence.statecourt import StateCourt  # noqa: E402
from evidence.youtube import YouTube, classify, duration_s  # noqa: E402

NO_ENV = {"LEADCHAIN_ENV_FILE": "/nonexistent/.env", "COURTLISTENER_TOKEN": "", "YOUTUBE_API_KEY": ""}


class Base(unittest.TestCase):
    env = NO_ENV

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = mock.patch.object(config, "CASES_DIR", self.tmp)
        self.p.start()
        self.e = mock.patch.dict(os.environ, self.env)
        self.e.start()
        self.c = sim.make_case(self.tmp)
        self.rec = sim.Recorder()
        self.f = sim.fetcher(self.c, self.rec)

    def tearDown(self):
        self.e.stop()
        self.p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def by_url(self, res, part):
        return next(i for i in res.items if part in i.url)


class TestStateCourt(Base):
    def test_court_documents(self):
        res = StateCourt(self.c, self.f, budget=5).run()
        self.assertEqual(res.status, "ok")
        self.assertEqual(len(res.items), 4)  # three documents + the court's case folder (docket)
        folder = next(i for i in res.items if i.kind == "docket")
        self.assertEqual((folder.case_number, folder.identity_status), ("2018CR2003", "matched"))
        order = self.by_url(res, "Sentencing")
        self.assertEqual((order.kind, order.identity_status, order.public_record_status, order.licence),
                         ("filing", "matched", "court-filed", "public-domain"))
        aff = self.by_url(res, "Affidavit")
        self.assertEqual((aff.kind, aff.licence), ("affidavit", "unknown"))  # a party filing: link only
        self.assertIn("archived copy: https://web.archive.org/web/", aff.use_notes)

    def test_index_down_is_unavailable_not_none_found(self):
        self.rec.routes = [("cdx/search/cdx", 503, b"")]
        res = StateCourt(self.c, self.f, budget=5).run()
        self.assertEqual(res.status, "unavailable")
        self.assertIn("source unavailable, rerun later", res.summary())

    def test_other_state_link_only(self):
        self.c.subject.update({"location": "Madison, Wisconsin", "case_numbers": [], "court": ""})
        res = StateCourt(self.c, self.f, budget=5).run()
        self.assertEqual(res.items, [])
        self.assertTrue(any("wcca.wicourts.gov" in m for m in res.manual))


class TestAgency(Base):
    def test_release_page_and_files(self):
        res = Agency(self.c, self.f, budget=14).run()
        kinds = {i.url.rsplit("/", 1)[-1]: (i.kind, i.identity_status) for i in res.items}
        self.assertEqual(kinds["2018cr2003-frederick-pd-body-camera-2018-08-13.mp4"], ("bodycam", "matched"))
        self.assertEqual(kinds["2018cr2003-cbi-interview-recording.mp4"], ("interrogation", "matched"))
        page = self.by_url(res, "people_v_watts_discovery_release")
        self.assertEqual(page.protected_people_present, "True")  # the page names the victims
        self.assertNotIn("Shanann", page.title)
        for i in res.items:
            self.assertEqual(i.public_record_status, "agency-released")
            self.assertEqual(i.licence, "unknown")  # state/local release: reuse terms not established

    def test_attachments(self):
        got = attachments([("/a/b.pdf", "Doc"), ("https://www.youtube.com/watch?v=x", ""), ("/p.html", "x")],
                          "https://www.weldgov.com/news/")
        self.assertEqual([g[2] for g in got], ["pdf", "video"])


class TestMugshot(Base):
    def test_doc_locators_are_links(self):
        res = Mugshot(self.c, self.f, budget=4).run()
        urls = {i.url for i in res.items}
        self.assertEqual(urls, {"https://appsdoc.wi.gov/lop/", "https://www.doc.state.co.us/oss/"})
        for i in res.items:
            # U4 (retest 6): a search form is a portal and its title states only what the page is
            self.assertEqual((i.kind, i.identity_status, i.licence), ("portal", "matched", "unknown"))
            self.assertIn("legal basis", i.use_notes)
            self.assertNotIn("Dodge", i.title)
            self.assertIn("search form", i.title)
        self.assertFalse(any("mugshots.com" in u for u, _ in self.rec.calls))


class TestCourtListener(Base):
    def test_no_token_skips_and_reports(self):
        res = CourtListener(self.c, self.f, budget=3).run()
        self.assertEqual(res.status, "skipped")
        self.assertIn("COURTLISTENER_TOKEN", res.reason)
        self.assertEqual(self.rec.calls, [])

    def test_with_token_header_only_and_namesake(self):
        with mock.patch.dict(os.environ, {"COURTLISTENER_TOKEN": "0123456789abcdef0123456789abcdef01234567"}):
            res = CourtListener(self.c, self.f, budget=3).run()
        url, headers = self.rec.calls[0]
        self.assertNotIn("0123456789abcdef", url)
        self.assertEqual(headers.get("Authorization"), "Token 0123456789abcdef0123456789abcdef01234567")
        # United States v. Christopher Watts, N.D. Ohio: not anchored by the case number, judge or court -> noise
        self.assertFalse(res.items)
        self.assertGreaterEqual(res.noise, 2)

    def test_anchored_docket_listed_and_never_bought(self):
        import json as _json
        cl = CourtListener(self.c, self.f, budget=3)
        cl.parse({"results": [{"caseName": "Watts v. Warden", "court": "Weld County District Court",
                               "docketNumber": "18CR2003", "docket_absolute_url": "/docket/1/watts/",
                               "dateFiled": "2019-01-01", "recap_documents": [
                                   {"description": "Order denying petition", "is_available": False,
                                    "absolute_url": "/docket/1/2/watts/"}]}]})
        self.assertTrue(cl.result.items)
        doc = next(i for i in cl.result.items if i.kind != "docket")
        self.assertNotIn("pacer", doc.url)
        self.assertIn("never bought", doc.use_notes)

    def test_licence_rules(self):
        self.assertEqual(licence_for("ORDER granting motion", "x")[0], "public-domain")
        self.assertEqual(licence_for("Indictment", "United States v. Doe")[0], "us-gov-work")
        self.assertEqual(licence_for("Motion to suppress", "Doe v. Roe")[0], "unknown")


class TestYouTube(Base):
    def test_no_key_skips(self):
        res = YouTube(self.c, self.f, budget=6).run()
        self.assertEqual(res.status, "skipped")

    def test_official_channels_only_catalog_only(self):
        with mock.patch.dict(os.environ, {"YOUTUBE_API_KEY": "AIzaTESTKEYTESTKEYTESTKEYTESTKEYTESTKE"}):
            res = YouTube(self.c, self.f, budget=6).run()
        self.assertTrue(all("AIza" not in u for u, _ in self.rec.calls))
        self.assertTrue(all(h.get("X-Goog-Api-Key") for u, h in self.rec.calls))
        searches = [u for u, _ in self.rec.calls if "/youtube/v3/search" in u]
        self.assertLessEqual(len(searches), 5)
        titles = {i.source_name: i for i in res.items}
        self.assertNotIn("Random Reacts", titles)  # not on the official list
        lc = titles["Law&Crime Network"]
        self.assertEqual((lc.kind, lc.public_record_status, lc.licence),
                         ("bodycam", "copyrighted-third-party", "all-rights-reserved"))
        da = titles["Weld County Government"]
        self.assertEqual((da.kind, da.public_record_status, da.use_notes),
                         ("press", "agency-released", "agency upload; check licence"))
        self.assertEqual(da.duration_s, "842")
        self.assertIn("ignored", res.reason)

    def test_cached(self):
        with mock.patch.dict(os.environ, {"YOUTUBE_API_KEY": "AIzaTESTKEYTESTKEYTESTKEYTESTKEYTESTKE"}):
            YouTube(self.c, self.f, budget=6).run()
            n = len(self.rec.calls)
            YouTube(self.c, self.f, budget=6).run()
        self.assertEqual(len(self.rec.calls), n)  # answers come from the cache
        for p in (self.c.dir / "evidence" / "cache" / "youtube").glob("*.json"):
            self.assertNotIn("AIzaTESTKEY", p.read_text())

    def test_classify_rules_beat_qwen(self):
        class Qwen:
            enabled = True

            def chat(self, *a, **k):
                return "bodycam"  # never accepted: not a low-risk kind
        self.assertEqual(classify("Chris Watts confession tape", "", Qwen())[0], "confession")
        self.assertEqual(classify("Untitled", "", Qwen())[0], "press")
        self.assertEqual(duration_s("PT1H2M3S"), "3723")


class TestArchive(Base):
    def test_items_licences_and_namesake(self):
        res = InternetArchive(self.c, self.f, budget=4).run()
        by = {i.url.rsplit("/", 1)[-1]: i for i in res.items}
        tv = by["kdvr-christopher-watts-sentencing-2018"]
        self.assertEqual(tv.public_record_status, "copyrighted-third-party")
        order = by[sim.IA_PD]
        self.assertEqual((order.kind, order.licence, order.identity_status), ("filing", "public-domain", "matched"))
        self.assertIn(f"download=https://archive.org/download/{sim.IA_PD}/sentencing-order.pdf", order.notes)
        # retest 5, G3: "Christopher Watts, 52, of Akron, Ohio" names the subject's name but no anchor of the case:
        # noise, counted and never listed
        self.assertNotIn("akron-council-minutes-1999", by)
        self.assertGreaterEqual(res.noise, 1)
        self.assertEqual(licence_of("http://creativecommons.org/publicdomain/zero/1.0/"), "cc0")


class TestMuckRock(Base):
    def test_completed_requests_only(self):
        res = MuckRock(self.c, self.f, budget=2).run()
        self.assertIn("status=done", self.rec.calls[0][0])
        self.assertEqual(len(res.items), 2)
        for i in res.items:
            self.assertEqual((i.public_record_status, i.licence, i.identity_status),
                             ("agency-released", "unknown", "matched"))


class TestRateLimit(Base):
    def test_adapter_waits_between_its_own_requests(self):
        waits = []
        self.f.sleep = waits.append
        MuckRock(self.c, self.f, budget=2).run()
        self.assertTrue(any(w >= 1.0 for w in waits), waits)  # second name search waited (min_interval 2 s)


class TestKinds(unittest.TestCase):
    def test_document_kinds(self):
        self.assertEqual(kind_from_text("sentencing order", document=True), "filing")
        self.assertEqual(kind_from_text("sentencing hearing"), "hearing")
        self.assertEqual(kind_from_text("911 call audio"), "audio911")
        self.assertEqual(kind_from_text("news conference after sentencing"), "press")


class TestDiscoverFetchPack(Base):
    env = {**NO_ENV, "YOUTUBE_API_KEY": "AIzaTESTKEYTESTKEYTESTKEYTESTKEYTESTKE"}

    def test_end_to_end(self):
        rep = core.discover(self.c, None, 40, None, self.f)
        self.assertEqual(rep["sources"]["courtlistener"]["status"], "skipped")
        items = core.list_items(self.c)
        self.assertFalse(any(i.fetched for i in items))  # nothing downloads by default
        self.assertEqual([i.item_id for i in items], [f"E{n:04d}" for n in range(1, len(items) + 1)])
        md = (self.c.dir / "EVIDENCE.md").read_text()
        for h in ("## Not found, check by hand", "## Records you could request", "## Not this person",
                  "Monetization needs a separate licence check."):
            self.assertIn(h, md)
        res = dict((i, (ok, why)) for i, ok, why in core.fetch(self.c, [i.item_id for i in items], self.f))
        got = [i for i in core.list_items(self.c) if i.fetched]
        self.assertEqual({i.licence for i in got} <= {"public-domain", "us-gov-work", "cc-by", "cc-by-sa", "cc0"}, True)
        self.assertEqual(len(got), 2)  # the court's sentencing order (archived copy) and the IA public-domain copy
        for i in got:
            p = self.c.dir / i.local_path
            self.assertTrue(p.exists() and p.with_name(p.name + ".json").exists())
        yt = next(i for i in items if i.source_type == "youtube")
        self.assertFalse(res[yt.item_id][0])
        # never overwrite: a second fetch of the same item keeps one file
        core.fetch(self.c, [got[0].item_id], self.f)
        self.assertEqual(len(list((self.c.dir / "evidence" / "raw").glob("E*.pdf"))), 2)
        pack = core.pack(self.c)
        for n in ("manifest.json", "evidence_items.csv", "EVIDENCE.md"):
            self.assertTrue((pack / n).exists())
        self.assertEqual(len(list((pack / "files").iterdir())), 2)
        man = json.loads((pack / "manifest.json").read_text())
        self.assertIn("Monetization needs a separate licence check.", man["notice"])
        self.assertEqual(len(man["files"]), 2)

    def test_changed_file_gets_a_suffix(self):
        core.discover(self.c, ["statecourt"], 10, None, self.f)
        iid = next(i.item_id for i in core.list_items(self.c) if i.licence == "public-domain")
        core.fetch(self.c, [iid], self.f)
        self.rec.routes = [("id_/http://www.courts.state.co.us", 200, sim.PDF + b"% v2\n")] + self.rec.routes
        core.fetch(self.c, [iid], self.f)
        names = sorted(p.name for p in (self.c.dir / "evidence" / "raw").glob("*.pdf"))
        self.assertEqual(len(names), 2)
        self.assertTrue(any("-v2" in n for n in names))

    def test_replay_parity(self):
        core.discover(self.c, None, 40, None, self.f)
        rc, live, rep = core.replay(self.c, Path(tempfile.mkdtemp()))
        self.assertEqual(live, rep)
        self.assertTrue((self.c.dir / "evidence_items.csv").exists())  # the live catalog is untouched

    def test_unknown_source(self):
        with self.assertRaises(ValueError):
            core.discover(self.c, ["pimeyes"], 10, None, self.f)


if __name__ == "__main__":
    unittest.main()
