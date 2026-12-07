"""Regression tests for the identity gate (namesake vs true match), BOP current-age logic,
and report / PDF agreement on verified counts. Offline."""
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
from guardrails import GuardrailError  # noqa: E402
from store import Case  # noqa: E402

WIKI = ("Christopher Lee Watts (born May 16, 1985) is an American convicted murderer who, in August 2018, "
        "murdered his pregnant wife and two daughters at their home in Frederick, Colorado.")
DENVERPOST = ("Chris Watts, 33, was sentenced Monday to five consecutive life sentences in Weld County District "
              "Court for murdering his family. Christopher Watts pleaded guilty earlier this month.")
OHIO = ("Christopher Watts was arrested Tuesday by Cleveland police on drug charges, according to Ohio court "
        "records. Watts was booked into the Cuyahoga County jail.")
COURTLISTENER = "United States v. Christopher Watts. District Court, N.D. Ohio. Indictment for wire fraud."
NAME_ONLY = "United States v. Christopher Watts. Indictment for wire fraud filed in federal court."


def watts(tmp: Path, **kw) -> Case:
    args = dict(case_name="Watts family murders", role="convicted", aliases=["Chris Watts", "Christopher Lee Watts"],
                dob="1985-05-16", location="Frederick, Colorado", base=tmp, slug="watts",
                court="Weld County District Court")  # known court: a jurisdiction anchor (two anchors are needed)
    args.update(kw)
    return Case.create("Christopher Watts", "crime", **args)


def write_raw(c: Case, name: str, text: str, url: str) -> dict:
    p = c.raw_dir / name
    p.write_text(f"URL: {url}\nTITLE: t\n---\n{text}", encoding="utf-8")
    return {"raw_file": f"raw/{name}", "sha256": (name * 64)[:64], "fetched_at": "2026-12-01T00:00:00Z"}


class TestAssess(unittest.TestCase):
    def setUp(self):
        self.c = watts(Path(tempfile.mkdtemp()))
        self.ids = identity.subject_identifiers(self.c)

    def test_country_is_not_a_location_token(self):
        c = watts(Path(tempfile.mkdtemp()), country="US")
        ids = identity.subject_identifiers(c)
        self.assertNotIn("united states", ids["loc"])
        self.assertEqual(ids["state"], "CO")
        self.assertEqual(identity.assess(ids, "Christopher Watts lives in the United States.")[0], "namesake?")

    def test_true_match_wikipedia(self):
        st, why = identity.assess(self.ids, WIKI)
        self.assertEqual(st, "matched")
        self.assertIn("date of birth", why)
        self.assertIn("location", why)

    def test_true_match_age_at_source_date(self):
        st, why = identity.assess(self.ids, DENVERPOST, url="https://www.denverpost.com/2018/11/19/chris-watts-sentenced/")
        self.assertEqual(st, "matched")
        self.assertTrue(any(r.startswith("age 33 fits on 2018-11-19") for r in why), why)

    def test_wrong_age_at_source_date_is_mismatch(self):
        st, _ = identity.assess(self.ids, "Christopher Watts, 52, was arrested.", date(2018, 8, 15))
        self.assertEqual(st, "mismatch")

    def test_undated_age_never_confirms_only_refutes(self):
        self.assertEqual(identity.assess(self.ids, "Christopher Watts, 33, was arrested.")[0], "namesake?")
        self.assertEqual(identity.assess(self.ids, "Christopher Watts, 79, was arrested.")[0], "mismatch")

    def test_namesake_other_state(self):
        # retest 4, A2: a page that puts the name in another state, with no anchor to the subject, is rejected
        st, why = identity.assess(self.ids, OHIO)
        self.assertEqual(st, "mismatch")
        self.assertIn("placed in a different state (Ohio)", why)
        self.assertEqual(identity.assess(self.ids, COURTLISTENER)[0], "mismatch")
        st, why = identity.assess(self.ids, NAME_ONLY)
        self.assertEqual(st, "namesake?")
        self.assertIn("name only", why)

    def test_age_alone_does_not_match_when_state_disagrees(self):
        # stricter rule: a person placed in another US state is a hard contradiction (rejected, not just possible)
        st, why = identity.assess(self.ids, "Christopher Watts, 33, of Toledo, Ohio, was charged.", date(2018, 9, 1))
        self.assertEqual(st, "mismatch")
        self.assertIn("placed in a different state (Ohio)", why)

    def test_contradicting_birth_year_and_middle_initial(self):
        self.assertEqual(identity.assess(self.ids, "Christopher Watts (born 1962) is a politician.")[0], "mismatch")
        self.assertEqual(identity.assess(self.ids, "Christopher J. Watts of Denver, Colorado was fined.")[0], "mismatch")
        # conjunctions are not middle names (one anchor, Frederick: possible, not rejected)
        self.assertEqual(identity.assess(self.ids, "Christopher and Shanann Watts lived in Frederick.")[0], "namesake?")

    def test_case_number(self):
        c = watts(Path(tempfile.mkdtemp()), case_numbers=["18CR3329"])
        ids = identity.subject_identifiers(c)
        st, why = identity.assess(ids, "People v. Christopher Watts, case 18-CR-3329.")
        self.assertEqual(st, "namesake?")  # one anchor only
        self.assertIn("case number", why)
        st, why = identity.assess(ids, "People v. Christopher Watts of Frederick, case 18-CR-3329.")
        self.assertEqual(st, "matched")

    def test_surname_only_is_not_a_name_match(self):
        # retest 3: a short name with one strong anchor (Frederick) is a possible match, never a full match
        self.assertEqual(identity.assess(self.ids, "Mr Watts was arrested in Frederick.")[0], "namesake?")
        # with no anchor it is still not a name match
        self.assertEqual(identity.assess(self.ids, "Mr Watts was arrested.")[0], "mismatch")
        self.assertEqual(identity.page_verdict(self.ids, "Mr Watts was arrested.")[0], "unconfirmed")

    def test_dob_formats(self):
        for s in ("born 16 May 1985", "DOB: 05/16/1985", "born 1985-05-16", "born on May 16th, 1985"):
            st, why = identity.assess(self.ids, f"Christopher Watts, {s}.")
            self.assertIn("date of birth", why, s)
            self.assertEqual(st, "namesake?", s)  # one anchor only
            self.assertEqual(identity.assess(self.ids, f"Christopher Watts of Frederick, {s}.")[0], "matched", s)


class TestBOP(unittest.TestCase):
    """BOP lists the age now: compare with DOB-now ±1, never with a 15-year window."""

    def _run(self, ages):
        c = watts(Path(tempfile.mkdtemp()))
        rows = [{"nameFirst": "CHRISTOPHER", "nameLast": "WATTS", "age": str(a), "inmateNum": f"0000{i}-000",
                 "faclName": "FCI Somewhere"} for i, a in enumerate(ages)]

        class R:
            status = 200
            url = "https://www.bop.gov/PublicInfo/execute/inmateloc"
            raw = {"raw_file": "raw/bop.txt", "sha256": "e" * 64, "fetched_at": "now"}

            def json(self):
                return {"InmateLocator": rows}

        f = mock.Mock()
        f.get.return_value = R()
        return c, crimerecord.bop_inmate(c, f, "L0001")

    def test_current_age(self):
        now = identity.age_on(date(1985, 5, 16), date.today())
        c, leads = self._run([now, now - 9, now + 12])
        # name + age never identifies a federal inmate: a possible namesake; the other two are rejected but kept
        self.assertEqual(len(leads), 3, [l.summary for l in leads])
        self.assertIn("identity=namesake?", leads[0].notes)
        self.assertTrue(all("identity=mismatch" in l.notes and "does not fit" in l.notes for l in leads[1:]))
        self.assertTrue(identity.current_age_fits(identity.subject_identifiers(c), now + 1))
        self.assertFalse(identity.current_age_fits(identity.subject_identifiers(c), now - 9))


class TestGate(unittest.TestCase):
    def setUp(self):
        self.c = watts(Path(tempfile.mkdtemp()))

    def test_t1_namesake_is_never_verified(self):
        c = self.c
        url = "https://www.courtlistener.com/opinion/1/united-states-v-watts/"
        lead = c.add_lead("document", "CourtListener opinion: United States v. Christopher Watts", ["L0001"],
                          source_url=url, found_by="courtlistener", notes=identity.note(*identity.assess(
                              identity.subject_identifiers(c), NAME_ONLY)))
        c.add_evidence(lead.lead_id, url, "source", {"sha256": "1" * 64}).tier = "T1"
        c.recompute_statuses()
        self.assertEqual(lead.status, "namesake?")
        with self.assertRaises(GuardrailError):
            c.set_status(lead.lead_id, "verified")

    def test_store_assesses_untagged_automated_hits_from_raw_text(self):
        c = self.c
        good_url = "https://en.wikipedia.org/wiki/Chris_Watts"
        bad_url = "https://www.cleveland.com/2019/03/02/watts-arrest.html"
        g = c.add_lead("mention", "Chris Watts — Wikipedia", ["L0001"], source_url=good_url, found_by="wikipedia")
        c.add_evidence(g.lead_id, good_url, "source", write_raw(c, "w.txt", WIKI, good_url)).tier = "T2"
        b = c.add_lead("mention", "Christopher Watts arrested", ["L0001"], source_url=bad_url, found_by="ddg")
        c.add_evidence(b.lead_id, bad_url, "source", write_raw(c, "o.txt", OHIO, bad_url)).tier = "T2"
        cl = c.add_lead("claim", "Watts was booked into the Cuyahoga County jail.", [b.lead_id], source_url=bad_url,
                        found_by="ddg")
        c.add_evidence(cl.lead_id, bad_url, "source", write_raw(c, "o.txt", OHIO, bad_url)).tier = "T2"
        c.save()
        self.assertEqual(g.status, "verified")
        self.assertIn("identity=matched", g.notes)
        self.assertEqual(b.status, "not-subject")   # retest 4, A2: placed in Ohio, nothing ties it to the subject
        self.assertIn("different state (Ohio)", identity.rejection_reason(b.notes))
        self.assertEqual(cl.status, "not-subject")  # claims inherit their document's verdict

    def test_report_and_pdf_agree(self):
        c = self.c
        url = "https://www.cleveland.com/2019/03/02/watts-arrest.html"
        ev = c.add_lead("claim", "Christopher Watts was arrested Tuesday by Cleveland police.", ["L0001"],
                        source_url=url, found_by="record:event",
                        notes="event=arrest; what=; where=; when=2019-03-02; identity=namesake?")
        c.add_evidence(ev.lead_id, url, "source", {"sha256": "2" * 64}).tier = "T2"
        c.save()
        text = report.build(c)
        self.assertIn("Verified: 0", text)
        self.assertIn("Possible namesakes: 1", text)
        ns = text.split("## Possible namesakes (not this person)")[1].split("## Dead ends")[0]
        self.assertIn("Cleveland", ns)
        safe = text.split("## Channel-safe facts")[1].split("## Timeline")[0]
        self.assertNotIn("Cleveland", safe)
        dg = crimerecord.record_digest(c)
        self.assertEqual(dg["verified_events"], 0)
        self.assertIn("No matched record", dg["status"])
        sheet = crimerecord.write_sheet(c).read_text()
        self.assertIn("Cleveland", sheet.split("## Possible namesakes (not this person)")[1])
        try:
            import dossier
        except ImportError:
            return
        d = dossier.Dossier(c)
        self.assertEqual(len(d.by_status["verified"]), 0)
        self.assertEqual(len(d.by_status["namesake?"]), 1)
        self.assertTrue(dossier.write(c).read_bytes().startswith(b"%PDF"))

    def test_namesake_page_does_not_link_accounts(self):
        from ingest import ingest_url
        from llm import LLM

        class R:
            title = "Christopher Watts arrested"
            url = "https://www.cleveland.com/x"
            text = OHIO
            links = ["https://github.com/someone", "https://x.com/someone"]
            raw = {"raw_file": "", "sha256": "3" * 64, "fetched_at": "now", "text": OHIO, "main": OHIO}
            meta = {}
        with mock.patch("ingest.fetch_with_archive", return_value=(R(), "live")):
            st = ingest_url(self.c, None, LLM(enabled=False), "https://www.cleveland.com/x", "L0001", "ddg")
        self.assertRegex(st["doc"].notes, r"identity=(namesake\?|mismatch)")
        self.assertFalse([l for l in self.c.leads.values() if l.type == "account"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
