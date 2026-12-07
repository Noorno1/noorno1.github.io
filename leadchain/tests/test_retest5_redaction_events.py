"""Retest 5: F6 (redaction over-reach), F3 (boilerplate events), F2 (dates written "Aug. 15" / "Nov. 6")."""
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

import config  # noqa: E402
import protect  # noqa: E402
from store import Case  # noqa: E402

SUBJ = ["Christopher Watts", "Chris Watts", "Christopher Lee Watts"]


def new_case(base: Path) -> Case:
    with mock.patch.object(config, "CASES_DIR", base):
        return Case.create("Christopher Watts", "crime", aliases=SUBJ[1:], dob="1985-05-16",
                           location="Frederick, Colorado", slug="w")


class TestF6RedactionNeedsAName(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.c = new_case(self.tmp)

    def test_sentence_start_the_is_never_a_witness(self):
        texts = ["The neighbour, The Denver Post reported, saw nothing.",
                 "Investigators interviewed a friend, The couple's neighbour Nate Trinastich.",
                 "The two met in 2010. A coworker, Nichol Kessinger, spoke to police."]
        for t in texts:
            protect.remember(self.c, protect.detect(t, SUBJ, []))
        hashes = self.c.meta["redact_hashes"]
        for w in ("The", "A", "Two", "Denver", "Post", "Investigators"):
            self.assertNotIn(protect._h(w), hashes, w)
        out = self.c.redact_output("The two met in 2010. Nate Trinastich and Nichol Kessinger spoke.")
        self.assertTrue(out.startswith("The two met in 2010."), out)
        self.assertNotIn("Trinastich", out)
        self.assertNotIn("Kessinger", out)

    def test_old_common_word_entries_are_purged(self):
        self.c.meta["redact_hashes"] = {protect._h("The"): "[witness]", protect._h("Bella"): "[child]"}
        self.c.save()
        with mock.patch.object(config, "CASES_DIR", self.tmp):
            c = Case("w")
        self.assertNotIn(protect._h("The"), c.meta["redact_hashes"])
        self.assertIn(protect._h("Bella"), c.meta["redact_hashes"])
        self.assertTrue(c.meta.get("subject_redaction_damage"))  # stored pages are re-fetched by the next lookup
        self.assertEqual(c.redact_output("The two met. Bella"), "The two met. [child]")

    def test_redact_never_replaces_a_common_word_even_if_listed(self):
        out, n = protect.redact("The two met.", {protect._h("The"): "[witness]"})
        self.assertEqual((out, n), ("The two met.", 0))

    def test_clean_name(self):
        self.assertEqual(protect.clean_name("The two"), "")
        self.assertEqual(protect.clean_name("The Nate Smith"), "Nate Smith")
        self.assertEqual(protect.clean_name("Frank Rzucek"), "Frank Rzucek")
        self.assertEqual(protect.clean_name("The Denver Post"), "")


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- F3: boilerplate is never an event
# Reconstructed from the retest-5 L0082 page (a TV-station article): a legal disclaimer with an update stamp
# appended. The page text was not available in this container; the two sentences are the ones the review quoted.
L0082_TEXT = ("Frederick police said Christopher Watts, 33, was taken into custody on Wednesday night. "
              "All suspects are presumed innocent until, and unless, a suspect is convicted of a crime. "
              "Update 11/6/2018 Chris Watts pleads guilty to all nine counts in Weld County District Court.")


class TestF3BoilerplateEvents(unittest.TestCase):
    def test_disclaimer_is_not_a_conviction(self):
        import crimerecord
        from extract import sentences
        evs = [crimerecord.event_from_sentence(s) for s in sentences(L0082_TEXT)]
        evs = [e for e in evs if e]
        self.assertFalse([e for e in evs if e["event"] == "conviction"], evs)
        self.assertFalse([e for e in evs if e["what"] == "a crime"])
        plea = [e for e in evs if e["event"] == "plea"]
        self.assertEqual(len(plea), 1)
        self.assertEqual((plea[0]["certainty"], plea[0]["when"].date().isoformat()), ("fact", "2018-11-06"))

    def test_generic_and_hypothetical_sentences(self):
        import crimerecord
        for s in ("A defendant is presumed innocent unless proven guilty in court, Watts' lawyer said.",
                  "If a suspect is convicted of murder in Colorado, the sentence is life, Watts was told.",
                  "Charges are merely accusations; Chris Watts is presumed innocent."):
            self.assertIsNone(crimerecord.event_from_sentence(s), s)

    def test_sentence_must_name_the_subject(self):
        import crimerecord
        from store import Case
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        c = new_case(tmp)
        doc = c.add_lead("document", "page", parents=["L0001"], source_url="https://www.example.com/a", found_by="t")
        ids = crimerecord.subject_identifiers(c)
        text = ("=== MAIN ARTICLE TEXT ===\nHe was arrested on August 15, 2018 after a search.\n\n"
                "Chris Watts pleaded guilty on November 6, 2018.")
        with mock.patch.object(crimerecord, "fetch_with_archive", lambda *a, **k: (None, "")):
            n = crimerecord._page_events(c, None, ids, "https://www.example.com/a", doc, "T2", text, None, "matched")
        self.assertEqual(n, 1)  # the pronoun-only sentence gives no event


# ---------------------------------------------------------------- F2: "Aug. 15" / "Nov. 6"
class TestF2DateFormats(unittest.TestCase):
    def test_extractor_dates(self):
        import crimerecord
        from datetime import date
        cases = [("Watts was arrested Aug. 15 after he confessed.", date(2018, 8, 20), "arrest", "2018-08-15"),
                 ("Watts was arrested on August 15, 2018.", None, "arrest", "2018-08-15"),
                 ("Chris Watts pleaded guilty Nov. 6 to nine counts.", date(2018, 11, 19), "plea", "2018-11-06"),
                 ("Chris Watts pleaded guilty on November 6, 2018.", None, "plea", "2018-11-06"),
                 ("On Nov. 6, Watts pleaded guilty, avoiding the death penalty (2018).", None, "plea", "2018-11-06")]
        for s, pub, ev, when in cases:
            with self.subTest(s=s):
                e = crimerecord.event_from_sentence(s, pub)
                self.assertEqual((e["event"], e["certainty"], e["when"].date().isoformat()), (ev, "fact", when))

    def test_year_from_publication_date_never_future(self):
        from datetime import date
        from extract import dated_spans
        self.assertEqual(dated_spans("arrested Dec. 30", date(2019, 1, 2))[0][1].year, 2018)
        self.assertEqual(dated_spans("arrested Aug. 15", None), [])  # no year anywhere: no date

    def test_check_watts_credits_both_forms(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import json

        import check_watts
        key = json.loads((ROOT / "tests" / "fixtures" / "watts_answer_key.json").read_text())
        arrest = next(k for k in key["key_facts"] if k["id"] == "arrest")
        plea = next(k for k in key["key_facts"] if k["id"] == "plea")

        class L:
            def __init__(self, summary, published):
                self.summary, self.source_url = summary, "https://www.coloradoan.com/x"
                self.notes = f"event=x; published={published}"

        def credited(kf, lead):
            t = check_watts._fact_text(lead).lower()
            return all(a.lower() in t for a in kf["all"]) and any(a.lower() in t for a in kf["any"])
        self.assertTrue(credited(arrest, L("Chris Watts was arrested Aug. 15 at his home.", "2018-08-16")))
        self.assertTrue(credited(arrest, L("Chris Watts was arrested on August 15, 2018.", "")))
        self.assertTrue(credited(plea, L("Chris Watts pleaded guilty Nov. 6 in Greeley.", "2018-11-07")))
        self.assertTrue(credited(plea, L("Chris Watts pleaded guilty on Nov. 6, 2018.", "")))
        self.assertFalse(credited(plea, L("Chris Watts pleaded guilty Nov. 6 in Greeley.", "2019-11-07")))  # wrong year
