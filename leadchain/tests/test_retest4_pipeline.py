"""Retest 4, A4-A6.

A4: the docket step reads the court's own public documents for the case number (Colorado Judicial Branch case
    folder, listed from the Internet Archive index): T1, identity-matched (case number in the court's file path,
    court, name, date of birth), record events and learned facts. PDF text comes from the text layer.
A5: a replay of a live capture gives the same verified / possible / rejected counts and keeps lead ids.
A6: save_fixtures prints what it wrote and refuses to overwrite without --force; pages that moved domain
    (thedenverchannel.com -> denver7.com) or were read from archive.org are found; Wayback CDX is capped per run;
    the blocked list is at the top of the sheet; exit 4 for zero verified, 3 only for a real leak.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import check_watts  # noqa: E402
import config  # noqa: E402
import courtdocs  # noqa: E402
import crimerecord  # noqa: E402
import identity  # noqa: E402
import watts_sim  # noqa: E402
from llm import LLM  # noqa: E402
from net import FetchRefused, Fetcher, pdf_text  # noqa: E402
from store import Case  # noqa: E402

FOLDER = "https://www.courts.state.co.us/userfiles/file/Court_Probation/19th_Judicial_District/caseofinterest/2018CR2003/"


def make_pdf(lines: list[str]) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=letter)
    y = 740
    for line in lines:
        cv.drawString(60, y, line)
        y -= 16
    cv.save()
    return buf.getvalue()


# a simulated court filing (test fixture text, written for this test; layout like a Colorado complaint)
PLEA = make_pdf(["DISTRICT COURT, WELD COUNTY, COLORADO", "Case Number: 18CR2003",
                 "THE PEOPLE OF THE STATE OF COLORADO v. CHRISTOPHER LEE WATTS, Defendant.",
                 "Date of birth: May 16, 1985.", "Filed November 6, 2018.",
                 "On November 6, 2018, Christopher Lee Watts pleaded guilty to nine counts in Weld County District Court."])


def case_with_facts(base: Path) -> Case:
    return Case.create("Christopher Watts", "crime", aliases=["Chris Watts", "Christopher Lee Watts"],
                       dob="1985-05-16", location="Frederick, Colorado", base=base, slug="w",
                       court="Weld County District Court", case_numbers=["18CR2003"])


def fake_fetcher(c: Case, routes: dict) -> Fetcher:
    f = Fetcher(c)

    def raw_get(url, headers=None, timeout=None):
        for k, (st, ctype, body) in routes.items():
            if k in url:
                return st, ctype, body, url
        return 404, "text/html", b"", url
    f._raw_get = raw_get
    f.robots_allows = lambda u: True
    f.sleep = lambda s: None
    f.use_trafilatura = False
    return f


class TestDocketDocuments(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.c = case_with_facts(self.tmp)

    def test_folder_and_case_number(self):
        self.assertEqual(courtdocs.full_case_number("18CR2003"), "2018CR2003")
        self.assertEqual(courtdocs.ordinal(19), "19th")
        self.assertEqual(courtdocs.ordinal(22), "22nd")
        fo = courtdocs.colorado_folders(self.c)
        self.assertEqual(fo[0]["prefix"], FOLDER.replace("https://", ""))

    def test_pdf_text_layer(self):
        self.assertIn("pleaded guilty", pdf_text(PLEA))

    def test_court_documents_are_read_and_matched(self):
        pdf_url = FOLDER + "PLEA AGREEMENT.pdf"
        cdx = json.dumps([["timestamp", "original", "mimetype", "statuscode"],
                          ["20181107000000", pdf_url.replace("https://", "http://"), "application/pdf", "200"],
                          ["20181107000000", FOLDER + "COMPLAINT AND INFORMATION.pdf", "application/pdf", "200"]]).encode()
        snap = f"https://web.archive.org/web/20181107000000/{pdf_url}"
        avail = json.dumps({"archived_snapshots": {"closest": {"available": True, "url": snap,
                                                                "timestamp": "20181107000000", "status": "200"}}}).encode()
        f = fake_fetcher(self.c, {
            "cdx/search/cdx?url=www.courts.state.co.us": (200, "application/json", cdx),
            "cdx/search/cdx": (200, "application/json", b"[]"),
            "archive.org/wayback/available?url=https%3A%2F%2Fwww.courts.state.co.us%2Fuserfiles%2Ffile%2F"
            "Court_Probation%2F19th_Judicial_District%2Fcaseofinterest%2F2018CR2003%2FPLEA": (200, "application/json", avail),
            "archive.org/wayback/available": (200, "application/json", b'{"archived_snapshots": {}}'),
            "web.archive.org/web/20181107000000/": (200, "application/pdf", PLEA)})
        rec = self.c.add_lead("document", "record search", [min(self.c.leads)], found_by="record")
        out = crimerecord.docket_documents(self.c, f, LLM(enabled=False), rec.lead_id)
        self.assertEqual(out["listed"], 2)
        self.assertGreaterEqual(out["read"], 1)
        doc = next(l for l in self.c.leads.values() if l.source_url == pdf_url.replace("%20", " ")
                   or l.source_url == pdf_url)
        self.assertEqual(doc.source_tier, "T1")
        self.assertEqual(identity.parse_note(doc.notes), "matched", doc.notes)
        events = [l for l in self.c.leads.values() if l.found_by == "record:event" and "plea" in l.notes]
        self.assertTrue(events, [l.summary for l in self.c.leads.values()])
        self.assertIn("documents", self.c.meta["steps"]["court_docket"])

    def test_index_unavailable_is_reported_not_none_found(self):
        f = fake_fetcher(self.c, {"cdx/search/cdx": (503, "text/html", b"")})
        docs, notes = courtdocs.list_colorado_documents(self.c, f)
        self.assertEqual(docs, [])
        self.assertTrue(any("unavailable" in n for n in notes), notes)


class TestWaybackCap(unittest.TestCase):
    def test_cdx_capped_and_reported(self):
        c = case_with_facts(Path(tempfile.mkdtemp()))
        f = fake_fetcher(c, {"cdx/search/cdx": (200, "application/json", b"[]")})
        for _ in range(f.cdx_cap):
            f.get("https://web.archive.org/cdx/search/cdx", params={"url": "x.com"}, store=False, purpose="t")
        with self.assertRaises(FetchRefused):
            f.get("https://web.archive.org/cdx/search/cdx", params={"url": "y.com"}, store=False, purpose="t")
        self.assertIn("web.archive.org (CDX search)", c.meta["unavailable_sources"])
        # the court-document listing has its own small pool
        f.get("https://web.archive.org/cdx/search/cdx", params={"url": "z"}, store=False, purpose="court docket x")

    def test_two_cdx_timeouts_stop_cdx(self):
        c = case_with_facts(Path(tempfile.mkdtemp()))
        f = Fetcher(c)
        f.robots_allows = lambda u: True
        f.sleep = lambda s: None

        def boom(url, headers=None, timeout=None):
            raise TimeoutError("timed out")
        f._raw_get = boom
        for _ in range(2):
            with self.assertRaises(TimeoutError):
                f.get("https://web.archive.org/cdx/search/cdx", params={"url": "a"}, store=False)
        with self.assertRaises(FetchRefused):
            f.get("https://web.archive.org/cdx/search/cdx", params={"url": "a"}, store=False)


class TestSheetAndExitCodes(unittest.TestCase):
    def test_blocked_list_at_the_top(self):
        c = case_with_facts(Path(tempfile.mkdtemp()))
        c.meta["unavailable_sources"] = {"html.duckduckgo.com": {"status": "202", "at": "2026-12-07T00:00",
                                                                 "note": "bot challenge"}}
        sheet = crimerecord.write_sheet(c).read_text()
        self.assertLess(sheet.index("html.duckduckgo.com"), sheet.index("**Status:**"))

    def test_zero_verified_exits_4_without_matched_material(self):
        import leadchain
        base = Path(tempfile.mkdtemp())

        def fake_job(c, llm, budget):
            crimerecord.write_sheet(c)
            return {}
        a = argparse.Namespace(name="Christopher Watts", alias=[], dob="1985-05-16", age_range="",
                               location="Frederick, Colorado", country="", case_number=[], footprint=False, budget=5,
                               vault=None, no_obsidian=True, no_llm=True, court=None, judge=None, facility=None,
                               custody=None, custody_state=None, sentence=None, slug=None)
        err = io.StringIO()
        with mock.patch.object(config, "CASES_DIR", base), mock.patch.object(leadchain, "_record_job", fake_job), \
                mock.patch.object(leadchain, "_dossier", lambda c: None), redirect_stdout(io.StringIO()), \
                mock.patch("sys.stderr", err):
            with self.assertRaises(SystemExit) as cm:
                leadchain.cmd_lookup(a)
        self.assertEqual(cm.exception.code, 4)
        self.assertIn("WARNING: 0 leads verified", err.getvalue())
        self.assertIn("redaction scan: PASS", err.getvalue())  # placeholders alone never fail the scan (exit 3)


def read_page(name: str) -> bytes:
    return (ROOT / "tests" / "fixtures" / "pages" / name).read_bytes()


class TestSaveFixtures(unittest.TestCase):
    def setUp(self):
        import save_fixtures
        self.sf = save_fixtures
        self.c = case_with_facts(Path(tempfile.mkdtemp()))
        self.out = Path(tempfile.mkdtemp())
        orig = save_fixtures.OUT
        save_fixtures.OUT = self.out
        self.addCleanup(setattr, save_fixtures, "OUT", orig)
        page = (ROOT / "tests" / "fixtures" / "pages" / "thedenverchannel.html").read_bytes()
        f = fake_fetcher(self.c, {"denver7.com": (200, "text/html", page),
                                  "web.archive.org/web/2018/https://people.com/x": (200, "text/html",
                                   (ROOT / "tests" / "fixtures" / "pages" / "people.html").read_bytes())})
        f.get("https://www.denver7.com/news/chris-watts")                    # the site moved from thedenverchannel.com
        f.get("https://web.archive.org/web/2018/https://people.com/x")       # read from archive.org

    def test_moved_and_archived_pages_found_and_no_overwrite(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            saved = self.sf.from_case(self.c.dir, ["thedenverchannel.com", "people.com"])
        self.assertEqual(sorted(p.name for p in saved), ["people.com.html.gz", "thedenverchannel.com.html.gz"])
        self.assertIn("wrote", buf.getvalue())
        backups = Path(tempfile.mkdtemp())
        orig = self.sf.BACKUP
        self.sf.BACKUP = backups
        self.addCleanup(setattr, self.sf, "BACKUP", orig)
        buf = io.StringIO()
        with redirect_stdout(buf):
            again = self.sf.from_case(self.c.dir, ["people.com"])
        self.assertEqual(again, [])
        self.assertIn("already up to date", buf.getvalue())
        # an older, different fixture: kept without --refresh, replaced with it (backup outside tests/)
        fx = self.out / "people.com.html.gz"
        fx.write_bytes(gzip.compress(read_page("people.html").replace(b"</body>", b"<p>older copy</p></body>")))
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(self.sf.from_case(self.c.dir, ["people.com"]), [])
        self.assertIn("not overwritten (use --refresh", buf.getvalue())
        with redirect_stdout(io.StringIO()):
            refreshed = self.sf.from_case(self.c.dir, ["people.com"], refresh=True)
        self.assertEqual(len(refreshed), 1)
        self.assertFalse(list(self.out.glob("*.bak-*")))            # nothing next to the fixtures
        self.assertTrue(list(backups.rglob("people.com.html.gz.bak-*")))
        with redirect_stdout(io.StringIO()):
            fx.write_bytes(b"x")
            forced = self.sf.from_case(self.c.dir, ["people.com"], force=True)
        self.assertEqual(len(forced), 1)


    def test_fixture_without_the_subjects_name_is_replaced(self):
        # an older version redacted "Watts" in the stored copies: such a fixture is replaced without --force
        bad = self.out / "people.com.html.gz"
        bad.write_bytes(gzip.compress(b"<html><body><p>" + b"[victim] was sentenced. " * 200 + b"</p></body></html>"))
        self.sf.SURNAME = "Watts"
        self.addCleanup(setattr, self.sf, "SURNAME", "")
        buf = io.StringIO()
        with redirect_stdout(buf):
            saved = self.sf.from_case(self.c.dir, ["people.com"])
        self.assertEqual(len(saved), 1, buf.getvalue())
        self.assertIn("no longer contains the subject's name", buf.getvalue())


class TestReplayParity(unittest.TestCase):
    """A5: the replay of a live capture matches the live run on verified, possible and rejected counts."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp())
        with mock.patch.object(config, "CASES_DIR", cls.base):
            cls.case, _ = watts_sim.run(cls.base)

    def test_counts_and_ids_match(self):
        work = Path(tempfile.mkdtemp())
        out = io.StringIO()
        with redirect_stdout(out):
            rc = check_watts.replay(self.case.dir, work=work)
        self.assertEqual(rc, 0, out.getvalue()[-2000:])
        self.assertIn("OK", out.getvalue().split("replay parity")[1].splitlines()[0])
        with mock.patch.object(config, "CASES_DIR", work):
            r = Case(self.case.slug)
        live = check_watts.counts(l.status for l in self.case.leads.values())
        self.assertEqual(check_watts.counts(l.status for l in r.leads.values()), live)
        self.assertGreater(len(r.meta.get("redact_hashes") or {}), 0)          # the scan is not vacuous
        same = [lid for lid, l in r.leads.items() if lid in self.case.leads
                and self.case.leads[lid].source_url == l.source_url]
        self.assertGreaterEqual(len(same), 0.95 * len(self.case.leads))
        doc_link = [l for l in r.leads.values() if "Wisconsin" in l.summary and l.found_by == "records:links"]
        self.assertTrue(all(l.status not in ("namesake?", "not-subject") for l in doc_link))


if __name__ == "__main__":
    unittest.main()
