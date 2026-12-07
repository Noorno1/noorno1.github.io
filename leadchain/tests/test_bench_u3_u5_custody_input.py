"""U3 (DOC person pages, never search forms), U4 (search forms are portals, never evidence of a fact) and U5 (input
echo is never evidence). Generic; fixtures written for this test (made-up subject)."""
from __future__ import annotations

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
import discover  # noqa: E402
import identity  # noqa: E402
from llm import LLM  # noqa: E402
from store import Case  # noqa: E402
from test_retest4_pipeline import fake_fetcher  # noqa: E402

NAME = "Jordan Quill Example"
FL_DETAIL = "https://pubapps.fdc.myflorida.com/OffenderSearch/detail.aspx?Page=Detail&DCNumber=V43312&TypeSearch=AI"


def html(body: str) -> bytes:
    return f"<html><head><title>Offender detail</title></head><body><main><p>{body}</p></main></body></html>".encode()


def fl_case(base: Path) -> Case:
    c = Case.create(NAME, "crime", aliases=["Jordan Example"], dob="1982-08-14", location="Harbor City, Florida",
                    base=base, slug="x", case_numbers=["2009CF009771"])
    c.meta["case_facts"] = {"doc_numbers": ["DC V43312"]}
    return c


class TestDocDetail(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_step(self, c, routes, ddg=()):
        seen = []
        f = fake_fetcher(c, routes)
        raw = f._raw_get

        def spy(url, headers=None, timeout=None):
            seen.append(url)
            return raw(url, headers, timeout)
        f._raw_get = spy
        rec = c.add_lead("document", "record search", [min(c.leads)], found_by="record")
        with mock.patch("crimerecord.ddg_search", lambda f_, q, **k: [{"url": u, "title": "t"} for u in ddg]):
            out = crimerecord.doc_detail_pages(c, f, LLM(enabled=False), rec.lead_id)
        return out, seen

    def test_detail_page_for_a_stated_number_counts_with_two_anchors(self):
        c = fl_case(self.tmp)
        page = html("Florida Department of Corrections. Name: JORDAN QUILL EXAMPLE. DC Number: V43312. "
                    "Birth Date: 08/14/1982. Current Facility: Lowell Correctional Institution. "
                    "Offense: 2009CF009771 solicitation to commit first degree murder. " + "Detail. " * 60)
        out, seen = self.run_step(c, {"DCNumber=V43312": (200, "text/html", page)})
        self.assertEqual(out["counted"], 1, out)
        self.assertIn(FL_DETAIL, seen)
        self.assertFalse([u for u in seen if u.endswith("search.aspx")], seen)  # the search form is never fetched
        doc = next(l for l in c.leads.values() if l.source_url == FL_DETAIL)
        self.assertEqual(doc.source_tier, "T1")
        self.assertIn("counts: the page itself matches two anchors", doc.notes)

    def test_detail_page_with_one_anchor_is_not_counted(self):
        c = fl_case(self.tmp)
        page = html("Florida Department of Corrections. Name: JORDAN QUILL EXAMPLE. DC Number: V43312. "
                    "Status: released. " + "Detail. " * 60)
        out, _ = self.run_step(c, {"DCNumber=V43312": (200, "text/html", page)})
        self.assertEqual(out["counted"], 0, out)
        doc = next(l for l in c.leads.values() if l.source_url == FL_DETAIL)
        self.assertIn("NOT counted", doc.notes)
        self.assertNotEqual(doc.status, "verified")

    def test_search_hits_keep_person_pages_and_drop_forms(self):
        c = fl_case(self.tmp)
        c.meta["case_facts"] = {}
        form = discover.STATE_DOC["FL"][1]
        results = "https://pubapps.fdc.myflorida.com/OffenderSearch/search.aspx?TypeSearch=AI"
        out, seen = self.run_step(c, {"DCNumber=": (200, "text/html", html("x"))}, ddg=[form, results, FL_DETAIL])
        self.assertEqual(out["candidates"], 1, out)
        self.assertNotIn(form, seen)

    def test_idaho_number_uses_the_department_person_page(self):
        c = Case.create(NAME, "crime", location="Moscow, Idaho", base=self.tmp, slug="y")
        c.meta["case_facts"] = {"doc_numbers": ["IDOC 123456"]}
        _, seen = self.run_step(c, {})
        self.assertIn("https://www.idoc.idaho.gov/content/prisons/resident-client-search/details/123456", seen)

    def test_doc_number_fact(self):
        new = identity.learn_case_facts(type("C", (), {"meta": {}})(), "Records list her as inmate DC number V43312.")
        self.assertEqual(new["doc_numbers"], ["DC V43312"])
        self.assertEqual(identity.fact_sig("doc_numbers", "FDC V43312"), identity.fact_sig("doc_numbers", "DC v43312"))


class TestFormsAreNeverFacts(unittest.TestCase):
    def test_custody_links_are_portals_without_evidence(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        c = fl_case(tmp)
        c.meta["case_facts"] = {"custody_state": "FL"}
        rec = c.add_lead("document", "record search", [min(c.leads)], found_by="record")
        links = discover.custody_links(c, rec.lead_id)
        self.assertTrue(links)
        for l in links:
            self.assertIn("search form", l.summary)
            self.assertNotIn("Lowell", l.summary)  # no facility claimed from a form
            self.assertFalse(c.evidence_for(l.lead_id))
        from ingest import corroborate_all
        corroborate_all(c)
        c.recompute_statuses()
        self.assertTrue(all(l.status != "verified" for l in links))


class TestInputEcho(unittest.TestCase):
    def test_command_line_dob_and_location_are_not_findings(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        c = Case.create(NAME, "crime", dob="1982-08-14", location="Harbor City, Florida", base=tmp, slug="z")
        self.assertEqual(crimerecord.case_fact_rows(c), [])
        crimerecord.write_sheet(c)
        sheet = (c.dir / "record.md").read_text()
        self.assertNotIn("1982-08-14", sheet)
        self.assertIn("No case facts stated by matched sources yet", sheet)
        import dossier
        self.assertEqual(dossier._sourced_dob(c), "not stated by a matched source")
        src = (ROOT / "dossier.py").read_text()
        self.assertIn("Date of birth (search input, not a finding)", src)
        self.assertNotIn('("Date of birth", s.get("dob")', src)


if __name__ == "__main__":
    unittest.main()
