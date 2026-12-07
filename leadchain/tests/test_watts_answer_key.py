"""Bug 8: the Watts acceptance check asserts the answer key (tests/fixtures/watts_answer_key.json).

The full lookup runs against a simulated network (tests/watts_sim.py: no internet). The checker must PASS on it,
and must FAIL when a wrong-person record, a wrong event label or a missing key fact is planted."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import check_watts  # noqa: E402
import config  # noqa: E402
import watts_sim  # noqa: E402
from store import ref_id  # noqa: E402

KEY = json.loads(check_watts.DEFAULT_KEY.read_text())


class WattsAnswerKey(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.patch = mock.patch.object(config, "CASES_DIR", cls.base)
        cls.patch.start()
        cls.case, cls.stats = watts_sim.run(cls.base)

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.tmp.cleanup()

    def evaluate(self, c=None):
        return check_watts.evaluate(c or self.case, KEY)

    def failed(self, res):
        return [label for label, ok, _ in res["checks"] if not ok]

    # ---- the simulated run passes the answer key --------------------------------------------------------------
    def test_main_passes_answer_key(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = check_watts.main("christopher-watts-record")
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn("answer key:", out.getvalue())

    def test_at_least_95_percent_correct_and_no_wrong_person(self):
        res = self.evaluate()
        self.assertGreaterEqual(res["pct"], 0.95, res["wrong"])
        self.assertFalse([k for k, v in res["wrong"].items() if any(x.startswith("wrong person") for x in v)])
        self.assertEqual(self.failed(res), [])

    def test_bop_77281_510_is_labelled_namesake_with_reason(self):
        bop = [l for l in self.case.leads.values() if ref_id("77281-510") in l.notes]
        self.assertTrue(bop)
        for l in bop:
            self.assertEqual(l.status, "not-subject")
            self.assertIn("federal custody", check_watts.identity.rejection_reason(l.notes))

    def test_every_key_fact_found(self):
        res = self.evaluate()
        self.assertEqual(res["missing"], [])
        for label in ("Judge Marcelo Kopcow", "Case number 2018CR2003",
                      "Custody: Dodge Correctional Institution, Waupun, WI", "Date of birth 16 May 1985"):
            self.assertTrue(res["facts"][label], label)

    def test_redaction_scan_clean(self):
        self.assertEqual(self.stats["redaction"]["leaks"], {})
        self.assertEqual(self.evaluate()["redaction"]["leaks"], {})

    # ---- planted errors make it FAIL --------------------------------------------------------------------------
    def _plant(self, **changes):
        """A copy of one verified lead with changes, scored without re-running the status pass."""
        c = self.case
        src = next(l for l in c.leads.values() if l.status == "verified")
        new = replace(src, lead_id="L9999", **changes)
        c.leads["L9999"] = new
        self.addCleanup(c.leads.pop, "L9999", None)
        with mock.patch.object(type(c), "recompute_statuses", lambda self: None):
            return self.evaluate(c)

    def test_wrong_person_record_fails(self):
        res = self._plant(summary="Christopher Watts, age 42, register no. 77281-510, Yazoo City Low II, "
                                  "released 10/15/2025", found_by="record:bop", notes="identity=matched (age 42)")
        self.assertIn("no wrong-person record among verified leads", self.failed(res))
        self.assertIn("wrong person", " ".join(res["wrong"]["L9999"]))

    def test_wrong_event_label_fails(self):
        res = self._plant(summary="Watts wanted to start a new life with his girlfriend.", found_by="record:event",
                          notes="event=wanted; certainty=fact; when=2018-08-01")
        self.assertIn("no wrong event labels", self.failed(res))

    def test_sentence_terms_labelled_charge_fails(self):
        res = self._plant(summary="He also received 48 years for the unlawful termination of a pregnancy.",
                          found_by="record:event", notes="event=charge; certainty=fact; when=")
        self.assertIn("no wrong event labels", self.failed(res))

    def test_pre_plea_conviction_fails(self):
        res = self._plant(summary="Watts was convicted of murder, prosecutors said.", found_by="record:event",
                          notes="event=conviction; certainty=fact; when=2018-11-06; published=2018-10-01")
        self.assertIn("no wrong event labels", self.failed(res))

    def test_related_stories_text_fails(self):
        res = self._plant(summary="Read more: Related stories about the Watts case", found_by="record:fact")
        self.assertIn("no navigation / related-stories text verified", self.failed(res))

    def test_missing_key_fact_fails(self):
        c = self.case
        judge = [l for l in c.leads.values() if l.status == "verified" and "Kopcow" in f"{l.summary} {l.notes}"]
        self.assertTrue(judge)
        old = {l.lead_id: l.status for l in judge}
        for l in judge:
            l.status = "open"

        def restore():
            for l in judge:
                l.status = old[l.lead_id]
        self.addCleanup(restore)
        with mock.patch.object(type(c), "recompute_statuses", lambda self: None):
            res = self.evaluate(c)
        self.assertIn("every key fact verified", self.failed(res))
        self.assertIn("Judge Marcelo Kopcow", res["missing"])

    def test_verified_possible_fails(self):  # retest 4, A3 (L0061)
        res = self._plant(summary="Christopher Watts will serve 3 life sentences for murdering wife",
                          found_by="record:event", notes="event=sentence; certainty=possible; when=2018-11-19")
        self.assertIn("certainty=possible", " ".join(res["wrong"]["L9999"]))
        self.assertTrue(self.failed(res))

    def test_ontario_namesakes_labelled(self):  # retest 4, A2 (L0067-L0069)
        for dom in ("thepeterboroughexaminer.com", "stcatharinesstandard.ca", "ottawasun.com"):
            hits = [l for l in self.case.leads.values() if dom in l.source_url]
            self.assertTrue(hits, dom)
            for l in hits:  # retest 5, F4: sealed as not-subject (Ontario: a hard contradiction), never open
                self.assertEqual(l.status, "not-subject", (dom, l.status, l.notes))

    def test_unlabelled_namesake_fails(self):
        c = self.case
        bop = next(l for l in c.leads.values() if ref_id("77281-510") in l.notes)
        old = bop.status
        bop.status = "open"
        self.addCleanup(setattr, bop, "status", old)
        with mock.patch.object(type(c), "recompute_statuses", lambda self: None):
            res = self.evaluate(c)
        self.assertIn("known namesakes kept and labelled 'namesake – not the subject'", self.failed(res))


if __name__ == "__main__":
    unittest.main()
