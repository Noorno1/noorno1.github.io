"""Bug 2 (wrong event labels, 9 of 48 verified) and bug 3 (a "Read more / Related stories" headline list became a
verified fact). The quotes below are reconstructed from the review's description of each lead."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import crimerecord  # noqa: E402
import report  # noqa: E402
from extract import claims_from_text, sentences  # noqa: E402
from net import html_to_text  # noqa: E402
from store import Case  # noqa: E402

C = crimerecord.classify_event


class TestWantedVerb(unittest.TestCase):
    """L0078, L0095, L0096, L0105: the verb 'wanted' is not a Wanted notice."""

    def test_L0078(self):
        self.assertIsNone(C("Watts told investigators he wanted to start a new life after the separation."))

    def test_L0095(self):
        self.assertIsNone(C("Chris Watts said he wanted a fresh start and asked his wife for a separation."))

    def test_L0096(self):
        self.assertIsNone(C("Prosecutors said Watts wanted out of his marriage in the weeks before August 13, 2018."))

    def test_L0105(self):
        self.assertIsNone(C("Watts wanted his wife to agree to a separation before she returned from the business trip."))

    def test_real_wanted_notice_still_detected(self):
        self.assertEqual(C("John Doe is wanted by the FBI for murder."), ("wanted", "fact"))
        self.assertEqual(C("He remains on the FBI's Ten Most Wanted list."), ("wanted", "fact"))


class TestPleaIsACourtPlea(unittest.TestCase):
    """L0102, L0111: a TV appeal or a press interview is not a court plea."""

    def test_L0102_tv_appeal(self):
        self.assertIsNone(C("Watts made a tearful plea for the safe return of his family in a TV interview on Aug. 14, 2018."))

    def test_L0111_press_interview(self):
        self.assertIsNone(C("Standing on his porch, Chris Watts pleaded with reporters for any information about his family."))

    def test_court_plea_detected(self):
        self.assertEqual(C("Chris Watts pleaded guilty to nine counts on November 6, 2018."), ("plea", "fact"))
        self.assertEqual(C("Watts pleaded not guilty at his first hearing."), ("plea", "fact"))


class TestPossibleIsNotFact(unittest.TestCase):
    def test_L0109_could_face_life_is_possible_sentence(self):
        self.assertEqual(C("Chris Watts could face a life sentence or the death penalty if the case goes to trial."),
                         ("sentence", "possible"))
        e = crimerecord.event_from_sentence("Chris Watts could face a life sentence.")
        self.assertEqual(crimerecord.event_label(e), "Possible sentence (not a fact)")
        self.assertIsNone(crimerecord.classify("Chris Watts could face a life sentence."))

    def test_modal_and_future_verbs(self):
        for s in ("Watts faces life in prison if convicted of first-degree murder.",
                  "Watts is scheduled to be sentenced on November 19, 2018.",
                  "Watts may be sentenced to life without parole.",
                  "Watts would serve life in prison under the deal, prosecutors said."):
            r = C(s)
            self.assertIsNotNone(r, s)
            self.assertEqual(r[1], "possible", s)

    def test_L0100_if_convicted_is_not_a_conviction(self):
        r = C("If convicted, Chris Watts could spend the rest of his life in prison.")
        self.assertEqual(r[1], "possible")
        self.assertNotEqual(crimerecord.classify("If convicted, Chris Watts could spend the rest of his life in prison."),
                            "conviction")

    def test_L0126_plea_with_future_sentence_is_a_plea(self):
        self.assertEqual(C("Watts pleaded guilty on Tuesday and is expected to be sentenced to life without parole "
                           "on Nov. 19."), ("plea", "fact"))
        self.assertEqual(C("Under the plea deal, Watts will serve life sentences without the possibility of parole."),
                         ("plea", "fact"))

    def test_real_sentence_is_a_fact(self):
        self.assertEqual(C("Chris Watts was sentenced to five life terms on November 19, 2018."), ("sentence", "fact"))
        self.assertEqual(C("Watts, who could have faced the death penalty, was sentenced to life."), ("sentence", "fact"))

    def test_received_years_with_counts_is_a_sentence_not_a_charge(self):
        s = ("He also received 48 years for the unlawful termination of a pregnancy and 12 years for each of three "
             "counts of tampering with a deceased human body, a total sentence of five life terms plus 84 years.")
        self.assertEqual(C(s), ("sentence", "fact"))
        self.assertEqual(C("He was charged with three counts of tampering with a deceased human body."),
                         ("charge", "fact"))
        self.assertEqual(C("He faces a sentence of 20 years if convicted."), ("sentence", "possible"))

    def test_negated_charge_is_not_an_event(self):
        self.assertIsNone(C("Watts has not been charged with any other crime."))


class TestPublishDateVsPlea(unittest.TestCase):
    """L0100: a 'conviction' taken from an article published before the guilty plea cannot be a fact."""

    def setUp(self):
        self.c = Case.create("Christopher Watts", "crime", dob="1985-05-16", location="Frederick, Colorado",
                             base=Path(tempfile.mkdtemp()), slug="w")

    def ev(self, text, url, notes):
        l = self.c.add_lead("claim", text, ["L0001"], source_url=url, found_by="record:event", notes=notes)
        self.c.add_evidence(l.lead_id, url, "source", {"sha256": "1" * 64, "raw_file": ""}).tier = "T2"
        return l

    def test_conviction_published_before_plea_is_demoted(self):
        plea = self.ev("Christopher Watts pleaded guilty on November 6, 2018.", "https://www.denverpost.com/a",
                       "event=plea; certainty=fact; what=; where=; when=2018-11-06; published=2018-11-06; identity=matched")
        early = self.ev("Christopher Watts was convicted of killing his family.", "https://www.cbsnews.com/b",
                        "event=conviction; certainty=fact; what=; where=; when=; published=2018-08-21; identity=matched")
        self.c.recompute_statuses()
        dg = crimerecord.record_digest(self.c)
        self.assertIn(early.lead_id, dg["demoted"])
        self.assertIn("certainty=possible", early.notes)
        self.assertIn("before the guilty plea on 2018-11-06", early.notes)
        self.assertNotIn(early.lead_id, [l.lead_id for m in dg["merged"].values() for l in m["leads"]])
        self.assertIn(plea.lead_id, [l.lead_id for m in dg["merged"].values() for l in m["leads"]])
        self.assertFalse(report.is_fact(early))
        sheet = crimerecord.write_sheet(self.c).read_text()
        self.assertIn("Possible conviction (not a fact)", sheet.split("## Possible or future events (not facts)")[1])

    def test_latest_event_wins(self):
        self.ev("Christopher Watts pleaded guilty on November 6, 2018.", "https://www.denverpost.com/a",
                "event=plea; certainty=fact; what=; where=; when=2018-11-06; published=2018-11-06; identity=matched")
        self.ev("Christopher Watts was sentenced on November 19, 2018.", "https://www.nytimes.com/c",
                "event=sentence; certainty=fact; what=; where=; when=2018-11-19; published=2018-11-19; identity=matched")
        self.c.recompute_statuses()
        dg = crimerecord.record_digest(self.c)
        self.assertIn("Latest event: Sentenced on 2018-11-19", dg["status"])


ARTICLE = ("Christopher Watts was sentenced on November 19, 2018 in Weld County District Court to life in prison "
           "without the possibility of parole. ") * 3
L0071_HTML = f"""<html><body><article><p>{ARTICLE}</p>
<div class="related-stories"><h3>Related stories</h3><ul>
<li><a href="/1">Chris Watts confesses to new details of the murders in prison interview 2019</a></li>
<li><a href="/2">Chris Watts wanted by FBI agents after leaving Colorado in 2018</a></li></ul></div>
<aside><a href="/3">Christopher Watts convicted of killing police officer in 2020</a></aside>
</article><p>Read more: Chris Watts transferred to federal prison in Texas in 2021</p></body></html>"""


class TestBoilerplateStripped(unittest.TestCase):
    """L0071: a 'Read more / Related stories' headline list is not part of the article."""

    def test_L0071_related_list_never_becomes_a_claim(self):
        text, _, links, _ = html_to_text(L0071_HTML)
        claims = [c for c, _ in claims_from_text(text, ["Christopher Watts", "Chris Watts"])]
        self.assertTrue(claims)
        for bad in ("confesses", "wanted by FBI", "police officer", "transferred to federal prison"):
            self.assertFalse([c for c in claims if bad in c], bad)
        self.assertEqual(len(links), 3)  # links are still collected (as leads), only their text is not article text

    def test_read_more_lines_in_plain_text(self):
        txt = ("Watts was sentenced on November 19, 2018 to five consecutive life sentences in Weld County.\n"
               "Read more\nChris Watts convicted of murders in Colorado court 2018\nChris Watts wanted man 2018\n\n"
               "Watts is held in a Wisconsin prison, the state Department of Corrections said in 2018.")
        out = sentences(txt)
        self.assertEqual(len(out), 2, out)
        self.assertFalse([s for s in out if "wanted man" in s])

    def test_wrapper_with_sidebar_class_keeps_the_article(self):
        html = f'<html><body><div class="layout has-sidebar"><p>{ARTICLE * 4}</p></div></body></html>'
        self.assertIn("Weld County District Court", html_to_text(html)[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
