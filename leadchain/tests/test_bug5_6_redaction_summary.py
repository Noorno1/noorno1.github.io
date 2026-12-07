"""Bug 5: page 1 promised that relatives and minors are redacted, yet the PDF named the victims' father and brother,
quoted "[surname], 55", named both child victims and a witness; the redactor turned a Wikipedia quote into
"met in [address redacted]". Bug 6: the Qwen summary said he "faces mandatory life imprisonment" after he was
sentenced. Names below are invented stand-ins for the people in the review."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import crimerecord  # noqa: E402
import protect  # noqa: E402
import report  # noqa: E402
from guardrails import redact  # noqa: E402
from store import Case  # noqa: E402

PAGE = ("Christopher Lee Watts killed his wife, Shanann, and their daughters, Bella, 4, and Celeste, 3, in Frederick. "
        "Shanann's father, Frank Rzucek, and her brother Frankie Rzucek spoke at the sentencing on November 19, 2018. "
        "Rzucek, 55, told the court he would never forgive him. Neighbor Nathan Trinastich gave police footage from "
        "his security camera. District Attorney Michael Rourke said the case was the worst he had seen.")
NAMES = ("Bella", "Celeste", "Frank Rzucek", "Frankie", "Rzucek", "Nathan Trinastich")


def case() -> Case:
    return Case.create("Christopher Watts", "crime", aliases=["Chris Watts", "Christopher Lee Watts"],
                       dob="1985-05-16", location="Frederick, Colorado", base=Path(tempfile.mkdtemp()), slug="w")


class TestDetect(unittest.TestCase):
    def test_minors_relatives_witnesses_detected(self):
        found = dict(protect.detect(PAGE, ["Christopher Watts", "Chris Watts", "Christopher Lee Watts"]))
        self.assertEqual(found.get("Bella"), "minor")
        self.assertEqual(found.get("Celeste"), "minor")
        self.assertEqual(found.get("Frank Rzucek"), "relative")
        self.assertEqual(found.get("Frankie Rzucek"), "relative")
        self.assertEqual(found.get("Nathan Trinastich"), "witness")
        self.assertNotIn("Michael Rourke", found)  # a public official
        self.assertNotIn("Christopher Lee Watts", found)

    def test_redact_list_holds_hashes_only(self):
        c = case()
        c.clean(PAGE)
        blob = str(c.meta.get("redact_hashes"))
        self.assertTrue(c.meta["redact_hashes"])
        for n in NAMES:
            self.assertNotIn(n, blob)


class TestEveryOutputRedacted(unittest.TestCase):
    def setUp(self):
        self.c = case()
        c = self.c
        url = "https://www.denverpost.com/2018/11/19/watts-sentencing/"
        doc = c.add_lead("document", "Denver Post: Watts sentencing", ["L0001"], source_url=url, found_by="record:ddg",
                         notes="identity=matched (full name, date of birth, location)")
        self.claim = c.add_lead("claim", PAGE, [doc.lead_id], source_url=url, found_by="record:ddg")
        c.add_evidence(self.claim.lead_id, url, "source", {"sha256": "1" * 64, "raw_file": ""}, quote=PAGE).tier = "T2"
        c.save()

    def test_stored_lead_and_quote(self):
        for n in NAMES:
            self.assertNotIn(n, self.claim.summary)
            self.assertNotIn(n, self.c.evidence[-1].quote)
        self.assertIn("[child], 4", self.claim.summary)
        self.assertIn("[relative], 55", self.claim.summary)  # the "[surname], 55" quote
        self.assertIn("[witness]", self.claim.summary)
        self.assertIn("District Attorney Michael Rourke", self.claim.summary)

    def test_name_found_later_is_redacted_in_earlier_leads(self):
        c = self.c
        early = c.add_lead("claim", "Wendy Smith described the night of August 13, 2018 to investigators.", ["L0001"])
        c.clean("Shanann's friend, Wendy Smith, called police.")
        c.save()
        self.assertNotIn("Wendy Smith", early.summary)

    def test_report_sheet_graph_pdf_and_scan(self):
        c = self.c
        import graph
        report.write(c)
        crimerecord.write_sheet(c)
        graph.write(c)
        extra = {}
        try:
            import dossier
            dossier.write(c)
            extra["dossier"] = "\n".join(dossier.LAST_TEXT)
            self.assertTrue(extra["dossier"])
        except ImportError:
            pass
        res = protect.require_clean(c, extra)
        self.assertFalse(res["leaks"])
        self.assertIn("report.md", res["checked"])
        self.assertIn("graph.html", res["checked"])

    def test_scan_fails_the_build_on_a_leak(self):
        c = self.c
        report.write(c)
        (c.dir / "record.md").write_text("Bella was named here by a broken writer.", encoding="utf-8")
        with self.assertRaises(protect.RedactionLeak):
            protect.require_clean(c)
        self.assertIn("record.md", c.meta["redaction_scan"]["leaks"])

    def test_add_person_names_are_scanned_too(self):
        c = self.c
        c.add_person("Jane Doe", "witness", redact_as="[witness]")
        with self.assertRaises(protect.RedactionLeak):
            protect.require_clean(c, {"extra": "Jane Doe testified."})


class TestAddressFalsePositive(unittest.TestCase):
    def test_met_in_year_via_is_not_an_address(self):
        q = "Watts and Shanann met in 2010 via Facebook and married on November 3, 2012."
        self.assertEqual(redact(q)[0], q)

    def test_real_addresses_still_redacted(self):
        self.assertIn("[address redacted]", redact("They lived at 2825 Saratoga Trail.")[0])
        self.assertIn("[address redacted]", redact("Bureau: 12 rue de la Paix, Paris")[0])
        self.assertIn("[address redacted]", redact("Ufficio in Via Roma 10, Milano")[0])


class FakeLLM:
    enabled = True

    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    def chat(self, system, user, max_tokens=None):
        self.prompts.append((system, user))
        return self.answer

    def summarise(self, text, n=40):
        return self.answer


class TestTimelineSummary(unittest.TestCase):
    def setUp(self):
        self.c = case()
        c = self.c
        for when, ev, text in (("2018-11-06", "plea", "Christopher Watts pleaded guilty on November 6, 2018."),
                               ("2018-11-19", "sentence", "Christopher Watts was sentenced to five life terms without "
                                                          "parole on November 19, 2018.")):
            url = f"https://www.nytimes.com/{when}/watts.html"
            l = c.add_lead("claim", text, ["L0001"], source_url=url, found_by="record:event",
                           notes=f"event={ev}; certainty=fact; what=; where=; when={when}; published={when}; identity=matched")
            c.add_evidence(l.lead_id, url, "source", {"sha256": "2" * 64, "raw_file": ""}).tier = "T2"
        c.recompute_statuses()

    def test_llm_gets_the_resolved_timeline_with_latest_event(self):
        llm = FakeLLM("Christopher Watts pleaded guilty on 6 November 2018 and was sentenced on 19 November 2018 to "
                      "five life terms without parole.")
        sheet = crimerecord.write_sheet(self.c, llm).read_text()
        system, user = llm.prompts[0]
        self.assertIn("ALREADY HAPPENED", system)
        self.assertIn("Sentenced on 2018-11-19", system)
        self.assertLess(user.index("2018-11-06"), user.index("2018-11-19"))
        self.assertIn("Summary (local LLM, from the resolved timeline only): Christopher Watts pleaded", sheet)

    def test_future_tense_for_past_events_is_rejected(self):
        llm = FakeLLM("Christopher Watts faces mandatory life imprisonment for the convictions.")
        sheet = crimerecord.write_sheet(self.c, llm).read_text()
        self.assertNotIn("faces mandatory life", sheet)
        self.assertIn("local LLM text was rejected: it used future or conditional wording", sheet)
        self.assertIn("was sentenced on 2018-11-19", sheet)

    def test_summary_naming_a_protected_person_is_rejected(self):
        self.c.clean(PAGE)
        llm = FakeLLM("Christopher Watts was sentenced in 2018; Frank Rzucek spoke at the hearing.")
        sheet = crimerecord.write_sheet(self.c, llm).read_text()
        self.assertNotIn("Frank Rzucek", sheet)
        self.assertIn("it named a protected person", sheet)


if __name__ == "__main__":
    unittest.main(verbosity=2)
