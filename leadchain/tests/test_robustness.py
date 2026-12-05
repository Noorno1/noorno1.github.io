"""Regression tests: incremental saves (a crash mid-run keeps what was found), handle caps,
common-name guesses and the per-handle time budget. Offline."""
from __future__ import annotations

import csv
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import footprint  # noqa: E402
from expand import run_job  # noqa: E402
from store import Case  # noqa: E402


def rows(path: Path) -> list[dict]:
    return list(csv.DictReader(path.open(encoding="utf-8")))


class TestIncrementalSave(unittest.TestCase):
    def test_crash_mid_job_keeps_every_lead_and_evidence_row(self):
        c = Case.create("Jordan Example", "crime", role="convicted", base=Path(tempfile.mkdtemp()), slug="inc")

        def body(job):
            for i in range(3):
                l = c.add_lead("mention", f"article {i}", ["L0001"], source_url=f"https://example.org/{i}",
                               found_by="manual")
                c.add_evidence(l.lead_id, l.source_url, "source", {"sha256": str(i) * 64})
                # leads.csv already holds this lead before the next one is found
                self.assertIn(l.lead_id, {r["lead_id"] for r in rows(c.leads_path)})
            raise KeyboardInterrupt("power cut")

        with self.assertRaises(KeyboardInterrupt):
            run_job(c, "expand", {}, body)
        fresh = Case("inc", base=c.base)
        self.assertEqual(len(fresh.leads), 4)
        self.assertEqual(len(fresh.evidence), 3)

    def test_no_autosave_outside_jobs(self):
        c = Case.create("Jordan Example", "crime", role="convicted", base=Path(tempfile.mkdtemp()), slug="ns")
        before = c.leads_path.read_text()
        c.add_lead("mention", "x", ["L0001"], source_url="https://example.org/x")
        self.assertEqual(c.leads_path.read_text(), before)


class TestHandles(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_common_name_skips_guesses_unless_linked(self):
        c = Case.create("Christopher Watts", "crime", role="convicted", base=self.tmp, slug="w")
        self.assertEqual(footprint.candidate_usernames(c, "Christopher Watts"), [])
        self.assertIn("very common name", c.meta["handle_note"])
        a = c.add_lead("account", "X account listed on Wikidata", ["L0001"], source_url="https://x.com/cwatts85",
                       found_by="wikidata:accounts")
        self.assertEqual(footprint.candidate_usernames(c, "Christopher Watts"), ["cwatts85"])
        a.status = "namesake?"
        self.assertEqual(footprint.candidate_usernames(c, "Christopher Watts"), [])

    def test_rare_name_guesses_and_cap(self):
        c = Case.create("Xandra Quellmoor", "crime", role="convicted", usernames=["xq1", "xq2"], base=self.tmp, slug="x")
        h = footprint.candidate_usernames(c, "Xandra Quellmoor")
        self.assertEqual(len(h), 3)  # default cap
        self.assertEqual(h[:2], ["xq1", "xq2"])  # supplied handles first
        self.assertEqual(len(footprint.candidate_usernames(c, "Xandra Quellmoor", cap=10)), 6)

    def test_per_handle_deadline_stops_probes(self):
        c = Case.create("Xandra Quellmoor", "crime", role="convicted", base=self.tmp, slug="d")
        f = mock.Mock()
        with mock.patch.object(footprint.config, "WMN_DATA") as p:
            p.read_text.return_value = ('{"sites": [{"name": "A", "uri_check": "https://a.example/{account}", '
                                        '"e_code": 200, "e_string": "x", "m_code": 404, "m_string": "y", "cat": "social"}]}')
            footprint.wmn_check(c, f, "xq", "L0001", deadline=time.monotonic() - 1)
        f.get.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
