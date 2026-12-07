"""Retest 4, A2 and A3.

A2: L0067-L0069 (thepeterboroughexaminer.com, stcatharinesstandard.ca, ottawasun.com) were plain "open" mentions, though
they are about other men named Christopher Watts in Ontario. A source that names the subject in full and fails to
reach two anchors is "namesake?"; one in another country or state, or with a contradiction (at large while the subject
serves life), is "not-subject" with the reason. Unfetched search hits are judged on their title.
A3: L0061 had certainty=possible yet status verified. Verification requires certainty=fact; check_watts fails on it.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import identity  # noqa: E402
from store import Case, now_iso  # noqa: E402

FIX = json.loads((ROOT / "tests" / "fixtures" / "namesakes" / "ontario.json").read_text())


def watts(tmp: Path) -> Case:
    c = Case.create("Christopher Watts", "crime", aliases=["Chris Watts", "Christopher Lee Watts"], dob="1985-05-16",
                    location="Frederick, Colorado", role="convicted", base=tmp, slug="watts",
                    court="Weld County District Court", case_numbers=["2018CR2003"],
                    sentence="five life sentences without parole", custody_state="WI")
    return c


class TestOntarioNamesakes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.c = watts(self.tmp)
        self.ids = identity.subject_identifiers(self.c)

    def test_unfetched_titles_are_labelled(self):
        root = min(self.c.leads)
        ids = []
        for h in FIX["hits"]:
            ids.append(self.c.add_lead("mention", h["title"], [root], source_url=h["url"], found_by="record:gdelt",
                                       confidence=0.2).lead_id)
        self.c.save()
        c = Case("watts", self.tmp)
        for lid, h in zip(ids, FIX["hits"]):
            l = c.leads[lid]
            self.assertIn(l.status, h["expect"], (lid, l.status, l.notes))
            self.assertIn("search title only", l.notes + identity.reason_of(l.notes) if l.status != "not-subject"
                          else "search title only")
        at_large = c.leads[ids[0]]
        self.assertEqual(at_large.status, "not-subject")
        self.assertIn("at large", identity.rejection_reason(at_large.notes))

    def test_fetched_pages_in_ontario_are_not_subject(self):
        for p in FIX["pages"]:
            st, why = identity.page_verdict(self.ids, p["text"], url=p["url"])
            self.assertEqual(st, "mismatch", (p["url"], why))
        st, why = identity.assess(self.ids, "Christopher Watts, a convicted sex offender, will live in the Ottawa area.")
        self.assertEqual((st, why[-1]), ("mismatch", "placed in another country (Canada)"))

    def test_other_state_without_anchor_is_not_subject(self):
        st, why = identity.assess(self.ids, "Christopher Watts was arrested Tuesday in Dayton, Ohio, police said.")
        self.assertEqual(st, "mismatch")
        self.assertIn("Ohio", why[-1])
        # the state the subject is held in is not "elsewhere"
        st, _ = identity.assess(self.ids, "Christopher Watts is held in Wisconsin, officials said.")
        self.assertEqual(st, "namesake?")

    def test_name_only_is_namesake_and_colorado_weld_case_matches(self):
        st, why = identity.assess(self.ids, "Christopher Watts was arrested, police said.")
        self.assertEqual(st, "namesake?")
        st, why = identity.assess(self.ids, "Christopher Watts of Frederick, Colorado was charged in Weld County "
                                            "District Court, case 2018CR2003.")
        self.assertEqual(st, "matched", why)
        # a Colorado page that mentions a Toronto newspaper is not placed abroad
        st, _ = identity.assess(self.ids, "Christopher Watts of Frederick, Colorado, the Toronto Sun reported.")
        self.assertNotEqual(st, "mismatch")

    def test_fetched_page_replaces_a_title_verdict(self):
        root = min(self.c.leads)
        l = self.c.add_lead("mention", "Christopher Watts sentenced", [root], source_url="https://www.denverpost.com/x",
                            found_by="record:ddg", confidence=0.2)
        self.c.save()
        self.assertEqual(identity.parse_note(l.notes), "namesake?")
        page = ("Christopher Watts of Frederick, Colorado was sentenced in Weld County District Court in case "
                "2018CR2003 to five life sentences without parole.")
        raw = self.c.raw_dir / "p.txt"
        raw.write_text("URL: x\n---\n" + page)
        self.c.add_evidence(l.lead_id, l.source_url, "source", {"raw_file": "raw/p.txt", "sha256": "ab" * 32,
                                                                 "fetched_at": now_iso()}, quote="x")
        self.c.recompute_statuses()
        self.assertEqual(identity.parse_note(l.notes), "matched", l.notes)
        self.assertNotIn("search title only", l.notes)


class TestPossibleIsNeverVerified(unittest.TestCase):
    def test_certainty_possible_blocks_verification(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        c = watts(tmp)
        root = min(c.leads)
        l = c.add_lead("claim", "Watts will serve 3 life sentences for murdering his wife", [root],
                       source_url="https://www.cnn.com/2018/a", found_by="manual",
                       notes="event=sentence; certainty=possible; identity=matched (full name, location, case number)")
        raw = c.raw_dir / "q.txt"
        raw.write_text("URL: x\n---\nWatts will serve 3 life sentences.")
        c.add_evidence(l.lead_id, l.source_url, "source", {"raw_file": "raw/q.txt", "sha256": "cd" * 32,
                                                           "fetched_at": now_iso()}, quote="x")
        c.recompute_statuses()
        self.assertNotEqual(l.status, "verified")
        ok, why = c.verification_basis(l)
        self.assertFalse(ok)
        self.assertIn("certainty=possible", why)
        l.notes = l.notes.replace("certainty=possible", "certainty=fact")
        c.recompute_statuses()
        self.assertEqual(l.status, "verified")


if __name__ == "__main__":
    unittest.main()
