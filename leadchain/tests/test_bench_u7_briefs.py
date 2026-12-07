"""U7 (usefulness bench): scribe-brief.md (crime, verified facts only, by act) and outreach-card.md (sales prospect,
one evidenced pain point, DRAFT opener <= 90 words, read-only dedupe against the n8n leads file)."""
from __future__ import annotations

import hashlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import briefs  # noqa: E402
import identity  # noqa: E402
import watts_sim  # noqa: E402
from store import Case  # noqa: E402


class TestScribeBrief(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp())
        with redirect_stderr(io.StringIO()):
            cls.case, _ = watts_sim.run(cls.base)
        identity.RUN_DATE = None
        # a dark-web lead (D4) that must never reach the brief, even if someone marked it verified
        cls.case.add_lead("claim", "Watts confessed to a secret accomplice named in a forum post.", [min(cls.case.leads)],
                          source_url="http://exampleforumxyz.onion/t/1", found_by="robin", confidence=0.2,
                          notes="T4; needs-public-confirm; found_by=robin")
        cls.text = briefs.build_scribe_brief(cls.case)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, True)

    def test_acts_in_order(self):
        pos = [self.text.index(f"### {a}") for a in briefs.ACTS]
        self.assertEqual(pos, sorted(pos))

    def test_card_from_verified_facts(self):
        self.assertIn("- **Case numbers:** 18CR2003", self.text)
        self.assertIn("- **Judge:** Marcelo Kopcow", self.text)
        self.assertIn("- **Prosecutor:** Michael Rourke", self.text)
        self.assertIn("Dodge Correctional Institution", self.text.split("Where the subject is now")[1].splitlines()[0])

    def test_every_listed_line_cites_a_source(self):
        body = self.text.split("## By act")[1].split("## Quotes")[0]
        for line in body.splitlines():
            if line.startswith("- ") and not line.startswith("- _"):
                self.assertRegex(line, r"\(\[T[123] [^\]]+\]\(https?://", line)

    def test_only_verified_material(self):
        verified_urls = {l.source_url for l in self.case.leads.values() if l.status == "verified"}
        for url in re.findall(r"\]\((https?://[^)]+)\)", self.text.split("## Documents")[0]):
            self.assertIn(url, verified_urls)

    def test_dark_web_and_protected_names_never_appear(self):
        self.assertNotIn("onion", self.text)
        self.assertNotIn("accomplice", self.text)
        for n in ("Shanann", "Bella", "Celeste", "Rzucek", "Trinastich"):
            self.assertNotIn(n, briefs.write_scribe_brief(self.case).read_text())

    def test_short_timeline_says_so_and_is_not_padded(self):
        n = len(re.findall(r"^- \*\*\d{4}-\d{2}-\d{2}\*\*", self.text.split("## Timeline")[1].split("## By act")[0], re.M))
        if n < 8:
            self.assertIn(f"Only {n} verified dated event(s)", self.text)


class TestOutreachCard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        c = Case.create("Sam Rivera", "sales-prospect", company="Harbor Dental Clinic", domain="harbordental.example",
                        location="Example City", base=self.tmp, slug="harbor")
        root = min(c.leads)
        site = c.add_lead("document", "Harbor Dental Clinic — About", [root], source_url="https://harbordental.example/about",
                          found_by="expand", confidence=0.6)
        c.add_evidence(site.lead_id, site.source_url, "source", {"raw_file": "", "sha256": "x" * 64,
                                                                  "fetched_at": "2026-12-01T10:00:00Z"})
        for text in ("Harbor Dental Clinic offers implants, orthodontics and teeth whitening for families.",
                     "Dr. Sam Rivera is the clinic director at Harbor Dental Clinic.",
                     "Harbor Dental Clinic is now hiring a dental nurse for its second chair."):
            cl = c.add_lead("claim", text, [site.lead_id], source_url=site.source_url, found_by="expand", confidence=0.6)
            c.add_evidence(cl.lead_id, site.source_url, "source", {"raw_file": "", "sha256": "x" * 64,
                                                                    "fetched_at": "2026-12-01T10:00:00Z"}, quote=text)
        dark = c.add_lead("claim", "Customers complain about long wait times (forum).", [root],
                          source_url="http://forumabc.onion/x", found_by="robin", confidence=0.2, notes="found_by=robin")
        c.add_evidence(dark.lead_id, dark.source_url, "source", {"raw_file": "", "sha256": "y" * 64,
                                                                  "fetched_at": "2026-12-01T10:00:00Z"})
        c.save()
        self.c = c

    def card(self, csv_text: str | None):
        p = self.tmp / "leads.csv"
        if csv_text is not None:
            p.write_text(csv_text)
        before = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
        text = briefs.build_outreach_card(self.c, p)
        if before:
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), before, "the leads file is read only")
        return text

    def test_card_contents(self):
        t = self.card(None)
        self.assertIn("- **Company:** Harbor Dental Clinic", t)
        self.assertIn("- **Website:** https://harbordental.example/", t)
        self.assertIn("implants, orthodontics and teeth whitening", t)
        self.assertIn("- **Role:** director", t)
        pain = t.split("## Pain point")[1].split("##")[0]
        self.assertIn("hiring", pain)
        self.assertIn("checked 2026-12-01", pain)
        self.assertIn("https://harbordental.example/about", pain)
        self.assertNotIn("onion", t)
        self.assertNotIn("wait times", t)  # the dark-web pain point is never used

    def test_opener_is_a_short_draft(self):
        t = self.card(None)
        self.assertIn("## Opener — DRAFT (never sent)", t)
        opener = t.split("## Opener — DRAFT (never sent)")[1].strip().splitlines()[0].lstrip("> ")
        self.assertLessEqual(len(opener.split()), 90)
        self.assertNotRegex(opener, r"(?i)we (?:helped|worked with|built|delivered)|our (?:clients|work for)")

    def test_dedupe_flags_an_earlier_contact(self):
        t = self.card("company,email_domain,contacted_at\nHarbor Dental Clinic,harbordental.example,2026-10-01\n")
        self.assertIn("**Already contacted on 2026-10-01**", t)
        t2 = self.card("company,website,date\nOther Co,other.example,2026-01-01\n")
        self.assertNotIn("Already contacted", t2)

    def test_dedupe_by_domain(self):
        t = self.card("name,website,last_contact\nHDC,https://www.harbordental.example/,2026-09-09\n")
        self.assertIn("**Already contacted on 2026-09-09**", t)

    def test_written_through_redaction_and_profile_gated(self):
        p = briefs.write_outreach_card(self.c, self.tmp / "absent.csv")
        self.assertTrue(p.name == "outreach-card.md" and p.exists())
        with self.assertRaises(ValueError):
            briefs.write_scribe_brief(self.c)


if __name__ == "__main__":
    unittest.main()
