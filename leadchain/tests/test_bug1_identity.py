"""Bug 1 (Watts review): wrong-person identity match. BOP register no. 77281-510 ("Christopher Watts, age 42,
Yazoo City Low II, released 10/15/2025") was marked matched on name + approximate age. A match now needs two
strong anchors; a hard contradiction rejects the source, which is KEPT and labelled "namesake – not the subject"."""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import crimerecord  # noqa: E402
import identity  # noqa: E402
import report  # noqa: E402
from store import NAMESAKE_LABEL, Case  # noqa: E402

DOB = date(1985, 5, 16)
NOW = identity.age_on(DOB, date.today())


def watts(**kw) -> Case:
    args = dict(case_name="Watts family murders", aliases=["Chris Watts", "Christopher Lee Watts"], dob="1985-05-16",
                location="Frederick, Colorado", base=Path(tempfile.mkdtemp()), slug="w")
    args.update(kw)
    return Case.create("Christopher Watts", "crime", **args)


def bop(c, rows):
    class R:
        status = 200
        url = "https://www.bop.gov/PublicInfo/execute/inmateloc"
        raw = {"raw_file": "raw/bop.txt", "sha256": "e" * 64, "fetched_at": "now"}

        def json(self):
            return {"InmateLocator": rows}
    f = mock.Mock()
    f.get.return_value = R()
    return crimerecord.bop_inmate(c, f, "L0001")


L0014 = {"nameFirst": "CHRISTOPHER", "nameLast": "WATTS", "age": str(NOW + 1), "inmateNum": "77281-510",
         "faclName": "Yazoo City Low II", "actRelDate": "10/15/2025"}


class TestBOPNamesake(unittest.TestCase):
    def test_L0014_name_and_approximate_age_is_never_matched(self):
        c = watts()  # only the date of birth is known
        lead = bop(c, [L0014])[0]
        self.assertNotIn("identity=matched", lead.notes)
        self.assertIn("identity=namesake?", lead.notes)
        self.assertIn("approximate age", lead.notes)
        c.recompute_statuses()
        self.assertNotEqual(lead.status, "verified")

    def test_L0014_rejected_when_case_facts_contradict(self):
        c = watts(custody="state", custody_state="WI", facility="Dodge Correctional Institution",
                  sentence="five life sentences without parole")
        lead = bop(c, [L0014])[0]
        c.recompute_statuses()
        self.assertEqual(lead.status, "not-subject")
        self.assertIn("federal custody", identity.rejection_reason(lead.notes))
        self.assertIn(NAMESAKE_LABEL, lead.summary)

    def test_release_contradicts_life_sentence(self):
        c = watts(sentence="life without parole")
        lead = bop(c, [L0014])[0]
        self.assertIn("release date 10/15/2025, but the subject is serving life without parole", lead.notes)

    def test_learned_facts_reject_L0014(self):
        c = watts()
        identity.learn_case_facts(c, "He was moved to Dodge Correctional Institution in Waupun, Wisconsin, to serve "
                                     "five consecutive life sentences without the possibility of parole.")
        lead = bop(c, [L0014])[0]
        c.recompute_statuses()
        self.assertEqual(lead.status, "not-subject")


class TestAnchors(unittest.TestCase):
    def setUp(self):
        self.c = watts(court="Weld County District Court", judge="Marcelo Kopcow", case_numbers=["2018CR2003"],
                       facility="Dodge Correctional Institution", custody="state", custody_state="WI",
                       sentence="five life sentences without parole", employer="Anadarko Petroleum")
        self.ids = identity.subject_identifiers(self.c)

    def test_name_plus_one_anchor_is_possible_namesake(self):
        st, why = identity.assess(self.ids, "Christopher Watts was arrested in Frederick.")
        self.assertEqual(st, "namesake?")
        self.assertIn("only one anchor (location); two are needed", why)

    def test_name_plus_approximate_age_is_possible_namesake(self):
        st, why = identity.assess(self.ids, "Christopher Watts, 34, was arrested.", date(2018, 11, 19))
        self.assertEqual(st, "namesake?")
        self.assertTrue(any(w.startswith("approximate age") for w in why), why)

    def test_two_anchors_match(self):
        for text, when in (("Christopher Watts, 33, was sentenced in Weld County.", date(2018, 11, 19)),
                           ("Christopher Watts (born May 16, 1985) worked for Anadarko Petroleum.", None),
                           ("Judge Marcelo Kopcow sentenced Christopher Watts in case 18CR2003.", None),
                           ("Christopher Watts is held at Dodge Correctional Institution serving five consecutive "
                            "life sentences.", None)):
            self.assertEqual(identity.assess(self.ids, text, when)[0], "matched", text)

    def test_case_numbers_are_the_same_number(self):
        self.assertEqual(identity.case_key("2018CR2003"), identity.case_key("18CR2003"))
        self.assertEqual(identity.case_key("18-CR-2003"), identity.case_key("2018 CR 2003"))
        self.assertNotEqual(identity.case_key("18CR2003"), identity.case_key("18CR3329"))

    def test_hard_contradictions_reject(self):
        cases = {
            "Christopher Watts, 33, of Toledo, Ohio, was charged in Weld County.": "placed in a different state (Ohio)",
            "Christopher Watts was released from prison in Weld County last year.": "reported released",
            "Christopher Watts (born 1962) of Frederick was fined.": "born 1962, not 1985",
        }
        for text, why in cases.items():
            st, reasons = identity.assess(self.ids, text, date(2018, 9, 1))
            self.assertEqual(st, "mismatch", text)
            self.assertIn(why, reasons[-1], text)
        st, reasons = identity.assess(self.ids, "Christopher Watts", record={"custody": "federal"})
        self.assertEqual(st, "mismatch")
        self.assertIn("federal custody", reasons[-1])

    def test_custody_state_is_not_a_wrong_state(self):
        st, _ = identity.assess(self.ids, "Christopher Watts, of Waupun, Wisconsin, is at Dodge Correctional "
                                          "Institution serving five consecutive life sentences.")
        self.assertEqual(st, "matched")


class TestLearnAndReassess(unittest.TestCase):
    def test_learns_case_number_judge_facility_custody_sentence(self):
        c = watts()
        new = identity.learn_case_facts(c, (
            "The People of the State of Colorado v. Christopher Lee Watts, Case No. 18CR2003, District Judge Marcelo "
            "Kopcow presiding in Weld County District Court. He was later moved to Dodge Correctional Institution in "
            "Waupun, Wisconsin. Watts was sentenced to five consecutive life sentences without the possibility of parole."))
        facts = c.meta["case_facts"]
        self.assertIn("18CR2003", facts["case_numbers"])
        self.assertIn("Marcelo Kopcow", facts["judges"])
        self.assertIn("Weld County District Court", facts["courts"])
        self.assertIn("Dodge Correctional Institution", facts["facilities"])
        self.assertEqual(facts["custody_state"], "WI")
        self.assertEqual(facts["custody"], "state")
        self.assertIn("life", facts["sentence"])
        self.assertTrue(new)

    def test_reassess_promotes_possible_match_after_learning(self):
        c = watts()
        url = "https://www.greeleytribune.com/2018/11/19/watts-sentenced/"
        text = "Chris Watts was sentenced in Weld County District Court by Judge Marcelo Kopcow."
        p = c.raw_dir / "g.txt"
        p.write_text(f"URL: {url}\n---\n{text}", encoding="utf-8")
        lead = c.add_lead("document", "Greeley Tribune", ["L0001"], source_url=url, found_by="news:wayback",
                          notes=identity.note(*identity.page_verdict(identity.subject_identifiers(c), text, url)))
        c.add_evidence(lead.lead_id, url, "source", {"raw_file": "raw/g.txt", "sha256": "a" * 64, "fetched_at": "x"})
        c.recompute_statuses()
        self.assertEqual(lead.status, "namesake?")
        identity.learn_case_facts(c, "Judge Marcelo Kopcow presided in Weld County District Court.")
        self.assertEqual(c.reassess_identity(), 1)
        c.recompute_statuses()
        self.assertEqual(lead.status, "verified")
        self.assertIn("identity=matched", lead.notes)


class TestNamesakesKeptAndLabelled(unittest.TestCase):
    def test_rejected_namesake_is_kept_in_its_own_section_with_reason(self):
        c = watts(custody="state", sentence="life without parole")
        bop(c, [L0014])
        c.save()
        text = report.build(c)
        sec = text.split("## Namesakes – not the subject (rejected)")[1].split("## Dead ends")[0]
        # retest 3: the row keeps the label and the reason; the other person's data is withheld (hashed)
        self.assertIn("details withheld", sec)
        self.assertIn(NAMESAKE_LABEL, sec)
        self.assertIn("reason: federal custody", sec)
        for other in ("77281-510", "Yazoo", "10/15/2025", "age " + L0014["age"]):
            self.assertNotIn(other, text, other)
        sheet = crimerecord.write_sheet(c).read_text()
        rej = sheet.split("## Namesakes – not the subject (rejected)")[1]
        self.assertIn("details withheld", rej)
        self.assertNotIn("77281-510", sheet)


if __name__ == "__main__":
    unittest.main(verbosity=2)
