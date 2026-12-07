"""Retest 3, problems 2 and 3 (identity part): with page text restored, the live path must verify and learn.

* A Wikipedia article matched on date of birth + location seeds the case facts (facility, custody state, sentence,
  court, judge, case number); every saved page is then re-assessed with them, and the DOC lookup runs for the
  custody state (Wisconsin) and the court-docket step for the case state.
* Zero verified leads while identity-matched material exists is a loud WARNING (lookup exits 4) and the record
  sheet says "Matched but unverified", never "No matched record found".
* tools/check_watts.py --replay re-runs the current code over a live case folder's saved pages: it passes on a
  good capture and fails on a capture whose pages came out empty (the regression the offline sim missed).
* News24 wrote the name "ChrisWatts" and was marked dead: one-word names and surname + anchor count, and a page
  that answered HTTP 200 is never dead."""
from __future__ import annotations

import gzip
import io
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
import crimerecord  # noqa: E402
import identity  # noqa: E402
import watts_sim  # noqa: E402
from net import Fetcher  # noqa: E402
from store import Case  # noqa: E402

WIKI_TEXT = ("Christopher Lee Watts (born May 16, 1985, in Spring Lake, North Carolina) murdered his family in "
             "Frederick, Colorado. On November 19, 2018, Watts was sentenced to five life sentences without the "
             "possibility of parole. In December 2018, Watts was transferred to Dodge Correctional Institution in "
             "Waupun, Wisconsin, due to safety concerns.")


def new_case(base=None):
    return Case.create("Christopher Watts", "crime", aliases=["Chris Watts", "Christopher Lee Watts"],
                       dob="1985-05-16", location="Frederick, Colorado", base=base or Path(tempfile.mkdtemp()), slug="w")


def add_page(c, url, text, found_by="record:gdelt"):
    root = min(c.leads)
    raw = c.raw_dir / f"{abs(hash(url))}.txt"
    raw.write_text(f"URL: {url}\nSHA256_ORIGINAL: {'0' * 64}\n---\n{text}", encoding="utf-8")
    doc = c.add_lead("document", url, [root], source_url=url, found_by=found_by)
    st, why = identity.page_verdict(identity.subject_identifiers(c), text, url)
    doc.notes = identity.note(st, why)
    c.add_evidence(doc.lead_id, url, "source", {"raw_file": f"raw/{raw.name}", "sha256": "0" * 64,
                                                 "fetched_at": "2026-12-07T00:00:00Z"})
    return doc


class TestWikipediaSeedsFactsAndReassesses(unittest.TestCase):
    def test_wikipedia_facts_are_anchors_and_saved_pages_are_reassessed(self):
        c = new_case()
        ids = identity.subject_identifiers(c)
        self.assertEqual(identity.page_verdict(ids, WIKI_TEXT)[0], "matched")  # DOB + Frederick; NC/WI do not reject
        # a news page saved BEFORE the facts were known: full name + facility + sentence, no DOB, no location
        news = add_page(c, "https://www.jsonline.com/story/news/2019/02/watts-dodge/",
                        "Christopher Watts is serving five life sentences without parole at Dodge Correctional "
                        "Institution, prison officials said.")
        self.assertEqual(identity.parse_note(news.notes), "namesake?")
        learned = identity.learn_case_facts(c, WIKI_TEXT)
        self.assertEqual(learned.get("custody_state"), "WI")
        self.assertIn("Dodge Correctional Institution", learned.get("facilities", []))
        self.assertEqual(learned.get("sentence"), "five life sentences without parole")
        f = Fetcher(c, offline=True)
        self.assertGreaterEqual(crimerecord.refresh_identity(c, f), 1)
        self.assertEqual(identity.parse_note(news.notes), "matched")
        self.assertIn("facility", identity.reason_of(news.notes))

    def test_facility_named_without_town_still_gives_custody_state(self):
        c = new_case()
        identity.learn_case_facts(c, "He is incarcerated at Dodge Correctional Institution. The prison, in "
                                     "Wisconsin, holds about 1,600 men.")
        self.assertEqual(identity.subject_identifiers(c).get("custody_state"), "WI")


class TestSimulatedLiveRun(unittest.TestCase):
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

    def test_doc_and_docket_steps_report_what_they_searched(self):
        self.assertIn("WI", self.stats["custody"]["states_searched"])
        self.assertEqual(self.stats["docket"]["state"], "CO")
        self.assertIn("2018CR2003", " ".join(self.stats["docket"]["case_numbers"]).replace("18CR2003", "2018CR2003"))

    def test_hostile_markup_pages_verify(self):
        for frag in ("nzherald.co.nz", "thedenverchannel.com", "news24.com"):
            docs = [l for l in self.case.leads.values() if frag in l.source_url and l.type in ("document", "mention")]
            self.assertTrue(docs, frag)
            self.assertTrue(any(l.status == "verified" for l in docs), (frag, [(l.status, l.notes[:120]) for l in docs]))

    def test_no_200_page_is_dead(self):
        for l in self.case.leads.values():
            if l.status == "dead":
                self.assertRegex(l.notes, r"404|410|gone", (l.lead_id, l.source_url, l.notes[:160]))

    def test_no_alarm_when_leads_verify(self):
        self.assertEqual(crimerecord.verification_alarm(self.case), "")

    def test_replay_of_a_good_capture_passes(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = check_watts.replay(self.case.dir, work=Path(tempfile.mkdtemp()))
        self.assertEqual(rc, 0, out.getvalue()[-3000:])
        self.assertIn("with an HTML copy", out.getvalue())

    def test_replay_of_an_empty_capture_fails(self):
        """A capture like the broken live run: HTML copies missing and news pages stored with no text."""
        bad = Path(tempfile.mkdtemp()) / self.case.dir.name
        shutil.copytree(self.case.dir, bad)
        shutil.rmtree(bad / "raw" / "html")
        for p in (bad / "raw").glob("*.txt"):
            head, sep, body = p.read_text(encoding="utf-8").partition("\n---\n")
            if "wikipedia.org" not in head and "CONTENT_TYPE: text/html" in head:
                p.write_text(head + sep, encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            rc = check_watts.replay(bad, work=Path(tempfile.mkdtemp()))
        self.assertEqual(rc, 1, out.getvalue()[-2000:])
        self.assertIn("FAIL  every key fact verified", out.getvalue())


class TestAlarmAndSheetWording(unittest.TestCase):
    def test_zero_verified_with_matched_claims_is_loud(self):
        c = new_case()
        doc = add_page(c, "https://www.cbsnews.com/news/chris-watts-pleads-guilty/",
                       "Published November 6, 2018. Christopher Watts, 33, of Frederick, Colorado, pleaded guilty "
                       "on November 6, 2018.")
        self.assertEqual(identity.parse_note(doc.notes), "matched")
        ev = c.add_lead("claim", "Christopher Watts, 33, of Frederick, Colorado, pleaded guilty on November 6, 2018.",
                        [doc.lead_id], source_url=doc.source_url, found_by="record:event",
                        notes="event=plea; certainty=fact; what=; where=; when=2018-11-06; published=; identity=matched")
        c.recompute_statuses()
        for l in (doc, ev):  # nothing could be verified (e.g. no fetched evidence for the claim)
            l.status = "open"
        alarm = crimerecord.verification_alarm(c)
        self.assertTrue(alarm.startswith("WARNING: 0 leads verified"))
        with mock.patch.object(c, "recompute_statuses", lambda: None):
            sheet = crimerecord.write_sheet(c).read_text()
        self.assertIn("Matched but unverified", sheet)
        self.assertIn("WARNING: 0 leads verified", sheet)
        self.assertNotIn("No matched record found", sheet)

    def test_lookup_exits_non_zero_on_the_alarm(self):
        import argparse
        import leadchain
        base = Path(tempfile.mkdtemp())

        def fake_job(c, llm, budget):
            add_page(c, "https://watts-case-notes.example.net/x", "Published November 6, 2018. Christopher Watts, 33, of "
                     "Frederick, Colorado, pleaded guilty on November 6, 2018.")
            for l in c.leads.values():
                l.status = "open"
            c.save()
            crimerecord.write_sheet(c)
            return {}
        a = argparse.Namespace(name="Christopher Watts", alias=["Chris Watts"], dob="1985-05-16", age_range="",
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


class TestShortAndCompactNames(unittest.TestCase):
    def setUp(self):
        self.ids = identity.subject_identifiers(new_case())

    def test_one_word_name_counts_as_the_alias(self):
        st, why = identity.assess(self.ids, "#ChrisWatts made an emotional plea in Frederick, Colorado, "
                                            "aged 33, on August 14, 2018.")
        self.assertNotEqual(why[-1], "full name not found")
        self.assertIn(st, ("matched", "namesake?"))

    def test_surname_with_two_anchors_matches_and_without_anchor_does_not(self):
        c = new_case()
        identity.learn_case_facts(c, WIKI_TEXT)
        ids = identity.subject_identifiers(c)
        st, why = identity.assess(ids, "Watts, held at Dodge Correctional Institution, is serving five life "
                                       "sentences without parole for the Frederick killings.")
        self.assertEqual(st, "matched", why)
        self.assertIn("short name only (surname)", why)
        self.assertEqual(identity.assess(ids, "Watts said nothing.")[0], "mismatch")

    def test_unnamed_200_page_is_open_not_dead(self):
        c = new_case()
        doc = add_page(c, "https://www.news24.com/x", "A father made an emotional plea on television in Colorado. " * 20)
        c.recompute_statuses()
        self.assertEqual(identity.parse_note(doc.notes), "unconfirmed")
        self.assertNotEqual(doc.status, "dead")


if __name__ == "__main__":
    unittest.main(verbosity=2)
