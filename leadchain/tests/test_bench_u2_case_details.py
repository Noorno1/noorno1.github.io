"""U2 (usefulness bench): prosecutor, investigating agencies, charges with counts, filing dates, venue change and a
second case number, and every trial / appeal event as a dated event. Generic rules; fixtures written for this test
(made-up subject)."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import crimerecord  # noqa: E402
import identity  # noqa: E402
from llm import LLM  # noqa: E402
from test_bench_u1_primary_docs import NAME, make_case  # noqa: E402
from test_retest4_pipeline import fake_fetcher, make_pdf  # noqa: E402


def facts(text: str, names=("Jordan Quill Example", "Jordan Example")) -> dict:
    return identity.learn_case_facts(type("C", (), {"meta": {}})(), text, names=list(names))


class TestFacts(unittest.TestCase):
    def test_prosecutor_office_and_agencies(self):
        f = facts("State Attorney Pat Morgan said detectives with the Harbor City Police Department and the "
                  "State Bureau of Investigation investigated. The Lake County State Attorney's Office filed charges. "
                  "Riley Stone, the county prosecutor, spoke after the verdict.")
        self.assertEqual(f["prosecutors"], ["Pat Morgan", "Riley Stone"])
        self.assertEqual(f["prosecutor_offices"], ["Lake County State Attorney's Office"])
        self.assertEqual(f["agencies"], ["Harbor City Police Department", "State Bureau of Investigation"])

    def test_agency_needs_an_investigation_sentence(self):
        self.assertNotIn("agencies", facts("The Harbor City Police Department sponsored a charity run."))

    def test_the_subject_is_never_the_prosecutor(self):
        self.assertNotIn("prosecutors", facts("Prosecutor Jordan Example was not involved."))

    def test_charges_with_counts_and_without(self):
        f = facts("Jordan Example was charged with two counts of first-degree murder and one count of arson. "
                  "In a separate case she was convicted of solicitation of first-degree murder.")
        self.assertEqual(f["charges"], ["2 counts of first-degree murder", "1 count of arson",
                                        "solicitation of first-degree murder"])

    def test_hedged_charges_are_not_facts(self):
        self.assertNotIn("charges", facts("She could face three counts of perjury if the jury agrees."))

    def test_counted_charge_not_repeated_uncounted(self):
        f = facts("He was charged with murder. He pleaded guilty to two counts of murder.")
        self.assertEqual(f["charges"], ["2 counts of murder"])

    def test_charge_signature_matches_across_wording(self):
        self.assertEqual(identity.fact_sig("charges", "3 counts of tampering with a deceased human body"),
                         identity.fact_sig("charges", "3 counts of Tampering with a deceased human body"))


class TestEvents(unittest.TestCase):
    CASES = [
        ("The Supreme Court denied her petition for certiorari on March 2, 2020.", "cert_denied"),
        ("Her first trial ended in a mistrial on June 3, 2016, after the jury deadlocked.", "mistrial"),
        ("On May 12, 2014, the appeals court reversed her conviction and ordered a new trial.", "reversal"),
        ("On April 1, 2025, she filed a federal habeas petition.", "habeas"),
        ("A change of venue was granted on September 1, 2023, and the case moved to Ada County.", "venue_change"),
        ("Prosecutors filed charges on August 20, 2018.", "filing"),
        ("Her retrial began on November 30, 2016.", "trial"),
    ]

    def test_each_event_is_dated(self):
        for text, ev in self.CASES:
            e = crimerecord.event_from_sentence(text)
            self.assertIsNotNone(e, text)
            self.assertEqual(e["event"], ev, text)
            self.assertEqual(e["certainty"], "fact", text)
            self.assertIsNotNone(e["when"], text)

    def test_hedged_appeal_event_is_not_a_fact(self):
        self.assertNotEqual(crimerecord.classify_event("The court could order a new trial."), ("reversal", "fact"))


class TestVenueChangePipeline(unittest.TestCase):
    def test_second_case_number_and_events_reach_the_sheet(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        c = make_case(tmp, "Moscow, Idaho", ["CR29-22-2805"], court="Latah County District Court")
        pdf = make_pdf(["IN THE DISTRICT COURT, LATAH COUNTY, IDAHO", "STATE OF IDAHO v. JORDAN QUILL EXAMPLE",
                        "Case No. CR29-22-2805",
                        "On September 1, 2023, a change of venue was granted for Jordan Quill Example and the case "
                        "moved to Ada County, Case No. CR01-24-31665.",
                        "Prosecuting Attorney Sam Rivera filed charges on January 5, 2023 against Jordan Quill Example.",
                        "Jordan Quill Example was charged with four counts of first-degree murder."])
        f = fake_fetcher(c, {"Current-Case-Summary.pdf": (200, "application/pdf", pdf),
                             "cdx/search/cdx": (200, "application/json", b"[]")})
        rec = c.add_lead("document", "record search", [min(c.leads)], found_by="record")
        crimerecord.docket_documents(c, f, LLM(enabled=False), rec.lead_id)
        cf = c.meta["case_facts"]
        self.assertIn(("24", "cr01", 31665), {identity.case_key(x) for x in cf["case_numbers"]})
        self.assertEqual(cf.get("prosecutors"), ["Sam Rivera"])
        self.assertIn("4 counts of first-degree murder", cf.get("charges", []))
        crimerecord.write_sheet(c)
        sheet = (c.dir / "record.md").read_text()
        self.assertIn("## Case facts", sheet)
        self.assertIn("| Prosecutor | Sam Rivera |", sheet)
        self.assertIn("CR01-24-31665", sheet)
        evs = {kv.get("event") for _, kv in crimerecord._events(c)}
        self.assertTrue({"venue_change", "filing"} <= evs, evs)


if __name__ == "__main__":
    unittest.main()
