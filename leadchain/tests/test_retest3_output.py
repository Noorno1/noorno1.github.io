"""Retest 3, problem 3: output quality.

* Redaction turned the adult victim into "[child]" ("born May 16, 1985 and [child] [child] [relative] (January 10,
  1984..."). An adult wife is never a child: "[victim]"; a whole name becomes one token.
* Rejected namesake rows printed other people's data (BOP register number, age, facility, release date): keep the
  count and the rejection reason, withhold (hash) the rest."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import config  # noqa: E402
import protect  # noqa: E402
import watts_sim  # noqa: E402
from store import Case, ref_id, scrub_reason  # noqa: E402

SUBJ = ["Christopher Watts", "Chris Watts", "Christopher Lee Watts"]
WIKI = ("Christopher Lee Watts (born May 16, 1985) murdered his pregnant wife, Shanann, and their two young daughters, "
        "Bella, 4, and Celeste, 3. Watts was born May 16, 1985 and Shanann Cathryn Rzucek (January 10, 1984 – "
        "August 13, 2018) married him in 2012. Shanann's father, Frank Rzucek, and her brother Frankie Rzucek spoke. "
        "Frank Rzucek said his daughter Shanann was a loving mother.")


def case() -> Case:
    return Case.create("Christopher Watts", "crime", aliases=SUBJ[1:], dob="1985-05-16", location="Frederick, Colorado",
                       base=Path(tempfile.mkdtemp()), slug="w")


class TestVictimNotChild(unittest.TestCase):
    def test_adult_wife_is_victim_daughters_are_children(self):
        found = dict(protect.detect(WIKI, SUBJ))
        self.assertEqual(found["Shanann"], "victim")
        self.assertEqual(found["Bella"], "minor")
        self.assertEqual(found["Celeste"], "minor")
        self.assertEqual(found["Frank Rzucek"], "relative")

    def test_adult_daughter_of_a_relative_is_not_a_child(self):
        found = dict(protect.detect("Frank Rzucek said his daughter Shanann was a loving mother.", SUBJ))
        self.assertNotEqual(found.get("Shanann"), "minor")

    def test_readable_one_token_per_person(self):
        out = case().clean(WIKI)
        self.assertIn("born May 16, 1985 and [victim] (January 10, 1984", out)
        self.assertNotRegex(out, r"\[(child|victim|relative|witness)\]\s+\[(child|victim|relative|witness)\]")
        self.assertIn("[child], 4, and [child], 3", out)
        self.assertIn("[relative] said his daughter [victim]", out)
        for name in ("Shanann", "Cathryn", "Rzucek", "Bella", "Celeste", "Frank", "Frankie"):
            self.assertNotIn(name, out, name)
        self.assertIn("Christopher Lee Watts", out)  # the subject stays


class TestRejectedNamesakeWithheld(unittest.TestCase):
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

    def outputs(self) -> dict[str, str]:
        import dossier
        out = {p.name: p.read_text(encoding="utf-8", errors="replace") for p in self.case.dir.iterdir()
               if p.name in protect.OUTPUTS}
        out["dossier.pdf"] = "\n".join(dossier.LAST_TEXT)
        return out

    def test_other_peoples_record_data_never_printed(self):
        rejected = [l for l in self.case.leads.values() if l.status == "not-subject"]
        self.assertTrue(rejected)
        for name, text in self.outputs().items():
            for other in ("77281-510", "Yazoo City", "10/15/2025", "Toledo"):
                self.assertNotIn(other, text, f"{other} in {name}")

    def test_count_and_reason_are_kept(self):
        bop = [l for l in self.case.leads.values() if ref_id("77281-510") in l.notes]
        self.assertEqual(len(bop), 1)
        self.assertEqual(bop[0].status, "not-subject")
        self.assertIn("details withheld", bop[0].summary)
        self.assertIn("rejected=federal custody (Bureau of Prisons)", bop[0].notes)
        report = (self.case.dir / "report.md").read_text()
        self.assertRegex(report, r"rejected namesakes?|Namesakes – not the subject")
        self.assertIn("federal custody (Bureau of Prisons), but the subject is held in state prison", report)

    def test_reason_scrubbed_of_other_peoples_numbers(self):
        self.assertEqual(scrub_reason("age 42 does not fit the date of birth (would be 41 now)"),
                         "age does not fit the date of birth")
        self.assertEqual(scrub_reason("release date 10/15/2025, but the subject is serving life without parole"),
                         "a release date, but the subject is serving life without parole")
        self.assertEqual(scrub_reason("different middle initial (J)"), "different middle initial")


if __name__ == "__main__":
    unittest.main(verbosity=2)
