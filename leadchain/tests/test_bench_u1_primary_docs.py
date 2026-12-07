"""U1 (usefulness bench): primary court documents as verification sources.

Offline: every page below is a fixture written for this test, for a made-up subject ("Jordan Quill Example"). The
rules are generic (any state, any case): case-number forms, per-state court hosts, archived-only hosts, the U.S.
Supreme Court docket, CourtListener free copies only, DocumentCloud as a labelled T2 copy, scanned PDFs needs-OCR.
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

import crimerecord  # noqa: E402
import identity  # noqa: E402
import primarydocs  # noqa: E402
from llm import LLM  # noqa: E402
from store import Case  # noqa: E402
from test_retest4_pipeline import fake_fetcher, make_pdf  # noqa: E402
from tiers import copy_label, tier_of  # noqa: E402

NAME = "Jordan Quill Example"


def blank_pdf() -> bytes:
    """A 'scanned' page: a drawing, no text layer."""
    import io
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    cv = canvas.Canvas(buf)
    cv.rect(50, 50, 400, 600, fill=1)
    cv.save()
    return buf.getvalue()


def make_case(base: Path, location: str, case_numbers: list[str], court: str = "") -> Case:
    return Case.create(NAME, "crime", aliases=["Jordan Example"], location=location, base=base, slug="x",
                       case_numbers=case_numbers, court=court)


class TestCaseNumberForms(unittest.TestCase):
    def test_forms(self):
        k = identity.case_key
        self.assertEqual(k("CR29-22-2805"), ("22", "cr29", 2805))
        self.assertEqual(k("4D11-3567"), ("11", "4dca", 3567))
        self.assertEqual(k("4D2011-3567"), k("4D11-3567"))
        self.assertEqual(k("9:20-cv-80000"), ("20", "fedcv", 80000))
        self.assertEqual(k("2009CF009771AMB"), k("09-CF-9771"))
        self.assertEqual(k("50-2009-CF-009771-AXXX-MB"), ("09", "cf", 9771))
        self.assertEqual(k("18CR2003"), k("2018CR2003"))

    def test_supreme_court_number_needs_its_context(self):
        self.assertIsNone(identity.case_key("he scored 19-7040"))
        self.assertIsNone(identity.case_key("No. 19-7040"))  # no 'Supreme Court' / 'certiorari' before it
        self.assertEqual(identity.case_key("The Supreme Court denied certiorari, No. 19-7040."), ("19", "us", 7040))
        probe = type("C", (), {"meta": {}})()
        new = identity.learn_case_facts(probe, "The U.S. Supreme Court denied a petition for certiorari in "
                                               "No. 19-7040 on March 2, 2020.")
        self.assertEqual(new["case_numbers"], ["19-7040 (U.S. Supreme Court)"])
        self.assertEqual(identity.case_court(identity.case_key(new["case_numbers"][0])), "scotus")

    def test_county_coded_and_appeal_numbers_are_learned(self):
        probe = type("C", (), {"meta": {}})()
        new = identity.learn_case_facts(probe, "The case, CR29-22-2805, moved; the appeal 4D11-3567 was decided.")
        self.assertEqual(new["case_numbers"], ["CR29-22-2805", "4D11-3567"])


class TestCourtHosts(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_state_court_summary_pdf_verifies_and_teaches_the_second_case_number(self):
        c = make_case(self.tmp, "Moscow, Idaho", ["CR29-22-2805"], court="Latah County District Court")
        summary = make_pdf(["IN THE DISTRICT COURT OF THE SECOND JUDICIAL DISTRICT, LATAH COUNTY, IDAHO",
                            "STATE OF IDAHO v. JORDAN QUILL EXAMPLE", "Case No. CR29-22-2805",
                            "Change of venue granted; the case continues in Ada County as Case No. CR01-24-31665.",
                            "On January 5, 2023, Jordan Quill Example was charged in Latah County District Court."])
        f = fake_fetcher(c, {
            "coi.isc.idaho.gov/docs/CR29-22-2805/Summary/Current-Case-Summary.pdf": (200, "application/pdf", summary),
            "cdx/search/cdx": (200, "application/json", b"[]")})
        rec = c.add_lead("document", "record search", [min(c.leads)], found_by="record")
        out = crimerecord.docket_documents(c, f, LLM(enabled=False), rec.lead_id)
        self.assertGreaterEqual(out["read"], 1, out)
        doc = next(l for l in c.leads.values() if "Current-Case-Summary" in (l.source_url or "")
                   and l.type == "document")
        self.assertEqual(doc.source_tier, "T1")
        self.assertEqual(identity.parse_note(doc.notes), "matched", doc.notes)
        nums = {identity.case_key(x) for x in c.meta["case_facts"]["case_numbers"]}
        self.assertIn(("24", "cr01", 31665), nums)  # the venue-change case number, from the court's own PDF

    def test_scanned_pdf_is_needs_ocr_and_teaches_nothing(self):
        c = make_case(self.tmp, "Moscow, Idaho", ["CR29-22-2805"])
        f = fake_fetcher(c, {"Current-Case-Summary.pdf": (200, "application/pdf", blank_pdf()),
                             "cdx/search/cdx": (200, "application/json", b"[]")})
        rec = c.add_lead("document", "record search", [min(c.leads)], found_by="record")
        out = crimerecord.docket_documents(c, f, LLM(enabled=False), rec.lead_id)
        self.assertEqual(out["needs_ocr"], 1, out)
        doc = next(l for l in c.leads.values() if "Current-Case-Summary" in (l.source_url or ""))
        self.assertIn("needs-OCR", doc.notes)
        self.assertFalse((c.meta.get("case_facts") or {}).get("case_numbers"))

    def test_robots_disallowed_court_is_read_only_from_its_archive_copy(self):
        c = make_case(self.tmp, "Boynton Beach, Florida", ["4D11-3567"])
        op_url = "http://www.4dca.org/opinions/June%202014/4D11-3567.op.pdf"
        cdx = json.dumps([["timestamp", "original", "mimetype", "statuscode"],
                          ["20140626000000", op_url, "application/pdf", "200"]]).encode()
        opinion = make_pdf(["DISTRICT COURT OF APPEAL OF THE STATE OF FLORIDA, FOURTH DISTRICT",
                            "JORDAN QUILL EXAMPLE, Appellant, v. STATE OF FLORIDA, Appellee.", "No. 4D11-3567",
                            "[June 25, 2014] Reversed and remanded for a new trial."] + ["Opinion text."] * 10)
        seen = []
        f = fake_fetcher(c, {"cdx/search/cdx?url=www.4dca.org": (200, "application/json", cdx),
                             "cdx/search/cdx": (200, "application/json", b"[]"),
                             "web.archive.org/web/20140626000000id_/": (200, "application/pdf", opinion)})
        raw = f._raw_get

        def spy(url, headers=None, timeout=None):
            seen.append(url)
            return raw(url, headers, timeout)
        f._raw_get = spy
        docs, _ = primarydocs.host_documents(c, f)
        d = next(d for d in docs if "4D11-3567" in d["url"])
        self.assertFalse(d["live"])
        rec = c.add_lead("document", "record search", [min(c.leads)], found_by="record")
        crimerecord.docket_documents(c, f, LLM(enabled=False), rec.lead_id)
        self.assertFalse([u for u in seen if u.startswith(("https://www.4dca.org", "http://www.4dca.org"))], seen)
        self.assertTrue([u for u in seen if "id_/" in u], seen)
        doc = next(l for l in c.leads.values() if "4D11-3567.op" in (l.source_url or "") and l.type == "document")
        self.assertEqual(doc.source_tier, "T1")

    def test_supreme_court_docket_listed_for_a_learned_docket_number(self):
        c = make_case(self.tmp, "Boynton Beach, Florida", ["19-7040 (U.S. Supreme Court)"])
        docs = primarydocs.scotus_documents(c)
        self.assertEqual(docs[0]["url"], "https://www.supremecourt.gov/docket/docketfiles/html/public/19-7040.html")
        self.assertEqual(tier_of(docs[0]["url"]), "T1")

    def test_number_pattern_matches_court_file_names(self):
        import re
        for cn, name in [("CR29-22-2805", "CR29-22-2805 Order.pdf"), ("4D11-3567", "4D11-3567.op.pdf"),
                         ("18CR2003", "2018CR2003 plea.pdf"), ("9:20-cv-80000", "20-cv-80000 order.pdf")]:
            self.assertTrue(re.search("(?i)" + primarydocs.number_pattern(identity.case_key(cn)), name), (cn, name))


class TestCopies(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.c = make_case(self.tmp, "Moscow, Idaho", [])

    def test_copy_labels(self):
        self.assertEqual(tier_of("https://law.justia.com/cases/florida/fourth-district-court-of-appeal/2014/4d11-3567.html"), "T1")
        self.assertIn("copy of court opinion", copy_label("https://caselaw.findlaw.com/court/fl-district-court-of-appeal/1.html"))
        self.assertEqual(tier_of("https://s3.documentcloud.org/documents/1/x.txt"), "T2")
        self.assertIn("public-record copy", copy_label("https://s3.documentcloud.org/documents/1/x.txt"))

    def test_courtlistener_without_token_is_skipped_and_says_so(self):
        with mock.patch.dict(os.environ, {"COURTLISTENER_TOKEN": ""}), mock.patch("config._ENV", {}):
            docs, notes = primarydocs.courtlistener_documents(self.c, fake_fetcher(self.c, {}))
        self.assertEqual(docs, [])
        self.assertIn("no COURTLISTENER_TOKEN", notes[0])

    def test_courtlistener_free_copies_only_and_token_never_in_a_url(self):
        recap = {"results": [{"caseName": "Example v. Warden", "docketNumber": "9:20-cv-80000", "court": "flsd",
                              "recap_documents": [
                                  {"is_available": True, "filepath_local": "recap/gov.uscourts.flsd.1/1.pdf",
                                   "description": "Order denying petition", "entry_date_filed": "2021-03-01"},
                                  {"is_available": False, "filepath_local": "", "description": "Petition"}]},
                             {"caseName": "Unrelated v. Someone", "docketNumber": "1:19-cv-1", "court": "nysd",
                              "recap_documents": [{"is_available": True, "filepath_local": "recap/x.pdf"}]}]}
        opin = {"results": [{"caseName": "Example v. State", "absolute_url": "/opinion/123/example-v-state/",
                             "court": "fladistctapp", "dateFiled": "2014-06-25", "docketNumber": "4D11-3567"}]}
        seen = []
        f = fake_fetcher(self.c, {"type=o": (200, "application/json", json.dumps(opin).encode()),
                                  "type=r": (200, "application/json", json.dumps(recap).encode())})
        raw = f._raw_get

        def spy(url, headers=None, timeout=None):
            seen.append((url, dict(headers or {})))
            return raw(url, headers, timeout)
        f._raw_get = spy
        with mock.patch.dict(os.environ, {"COURTLISTENER_TOKEN": "tok-test-not-real"}):
            docs, notes = primarydocs.courtlistener_documents(self.c, f)
        urls = [d["url"] for d in docs]
        self.assertIn("https://www.courtlistener.com/opinion/123/example-v-state/", urls)
        self.assertIn("https://storage.courtlistener.com/recap/gov.uscourts.flsd.1/1.pdf", urls)
        self.assertEqual(len(urls), 2, urls)  # the unavailable (PACER-only) file and the unrelated case are left out
        self.assertFalse([u for u, _ in seen if "tok-test-not-real" in u])
        self.assertTrue(all(h.get("Authorization") == "Token tok-test-not-real" for _, h in seen))
        log = (self.c.dir / "raw" / "requests.log")
        if log.exists():
            self.assertNotIn("tok-test-not-real", log.read_text())

    def test_documentcloud_public_copy_named_only(self):
        res = {"results": [{"id": 77, "slug": "example-affidavit", "title": "Jordan Example arrest affidavit",
                            "access": "public", "asset_url": "https://s3.documentcloud.org/",
                            "canonical_url": "https://www.documentcloud.org/documents/77-example-affidavit",
                            "organization": {"name": "A Newsroom"}, "created_at": "2023-01-06T00:00:00Z"},
                           {"id": 78, "slug": "other", "title": "Budget report", "access": "public"},
                           {"id": 79, "slug": "x", "title": "Example private", "access": "private"}]}
        f = fake_fetcher(self.c, {"api.www.documentcloud.org": (200, "application/json", json.dumps(res).encode())})
        docs, notes = primarydocs.documentcloud_documents(self.c, f)
        self.assertEqual([d["url"] for d in docs], ["https://s3.documentcloud.org/documents/77/example-affidavit.txt"])
        self.assertIn("public-record copy", docs[0]["label"])
        self.assertIn("uploaded by A Newsroom", docs[0]["title"])


if __name__ == "__main__":
    unittest.main()
