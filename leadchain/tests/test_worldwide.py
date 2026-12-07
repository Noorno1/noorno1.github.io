"""Tests for worldwide sources, platforms and the criminal-record lookup (offline)."""
from __future__ import annotations

import sys
import tempfile
from datetime import date
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import crimerecord  # noqa: E402
import intl  # noqa: E402
from guardrails import GuardrailError, check_url, redact  # noqa: E402
from platforms import Profile, cross_signals, registry  # noqa: E402
from store import Case  # noqa: E402
from tiers import tier_of  # noqa: E402


class TestCountries(unittest.TestCase):
    def test_resolve(self):
        for text, code in (("Frederick, Colorado", "US"), ("Al Quoz, Dubai, UAE", "AE"), ("Leeds", "GB"),
                           ("München, Deutschland", "DE"), ("Pune, India", "IN"), ("São Paulo, Brasil", "BR"),
                           ("Toronto, Ontario", "CA"), ("uk", "GB"), ("FR", "FR")):
            self.assertEqual(intl.resolve(text), code, text)

    def test_links_cover_courts_and_companies(self):
        self.assertGreaterEqual(len(intl.COUNTRIES), 40)
        for code in intl.COUNTRIES:
            self.assertTrue(intl.links(code, "courts", "x"))
            self.assertTrue(intl.links(code, "companies", "x"))


class TestTiers(unittest.TestCase):
    def test_worldwide_tiers(self):
        cases = {"https://www.bbc.co.uk/news/x": "T2", "https://www.thehindu.com/x": "T2", "https://www.spiegel.de/x": "T2",
                 "https://www.gov.uk/x": "T1", "https://www.police.uk/x": "T3", "https://www.met.police.uk/x": "T1",
                 "https://www.mha.gov.in/x": "T1", "https://www.moj.go.jp/x": "T1", "https://www.interpol.int/x": "T1",
                 "https://www.bailii.org/x": "T1", "https://abcnews.go.com/x": "T2", "https://www.gob.mx/x": "T3",
                 "https://www.sat.gob.mx/x": "T1", "https://mugshots.com/x": "T4", "https://www.reddit.com/r/x": "T4",
                 "https://someblog.example/x": "T3", "https://www.justice.gouv.fr/x": "T1"}
        for url, t in cases.items():
            self.assertEqual(tier_of(url), t, url)

    def test_aggregators_allowed_but_resellers_blocked(self):
        check_url("https://mugshots.com/US-States/x.html")
        for bad in ("https://www.rapsheets.org/x", "https://www.nsopw.gov/x", "https://www.spokeo.com/x"):
            with self.assertRaises(GuardrailError):
                check_url(bad)


class TestRedactionWorldwide(unittest.TestCase):
    def test_international_addresses_and_phones(self):
        samples = {
            "Er wohnt in der Hauptstraße 12, Handy: 0151 23456789.": ("Hauptstraße 12", "23456789"),
            "Elle habite au 12 rue de la Paix. Tél: 06 12 34 56 78.": ("rue de la Paix", "56 78"),
            "Vive en la Calle Mayor 5. Su móvil: 612 345 678.": ("Calle Mayor 5", "345 678"),
            "He lives at 14 Acacia Avenue, Leeds, LS1 4AB. Mobile 07700 900123.": ("Acacia Avenue", "LS1 4AB", "900123"),
            "Flat No. 302, Shivaji Nagar, Pune. WhatsApp +91 98765 43210.": ("302", "43210"),
            "Hij woont op Kerkstraat 4.": ("Kerkstraat 4",),
        }
        for text, leaks in samples.items():
            out, _ = redact(text)
            for leak in leaks:
                self.assertNotIn(leak, out, f"{text} -> {out}")

    def test_dates_and_legal_numbers_survive(self):
        for t in ("He was sentenced on 19 November 2018 to 5 life terms in case 18CR1890.",
                  "Section 302 of the Indian Penal Code; Article 6 of the Convention.",
                  "The trial began on 2019-03-04 and lasted 12 days."):
            self.assertEqual(redact(t)[0], t)

    def test_accent_insensitive_protected_names(self):
        out, _ = redact("José Martinez and Jose Martínez spoke.", protected=[{"name": "José Martínez", "redact_as": "[relative]"}])
        self.assertEqual(out, "[relative] and [relative] spoke.")


class TestPlatforms(unittest.TestCase):
    def test_at_least_50_named_platforms(self):
        self.assertGreaterEqual(len(registry()), 50)

    def test_cross_links_confirm_accounts(self):
        tmp = Path(tempfile.mkdtemp())
        c = Case.create("Demo Person", "crime", role="convicted", base=tmp, slug="p")
        a = Profile("GitHub", "demo", "https://github.com/demo", links=["https://bsky.app/profile/demo.bsky.social"],
                    raw={"sha256": "a" * 64})
        b = Profile("Bluesky", "demo.bsky.social", "https://bsky.app/profile/demo.bsky.social", raw={"sha256": "b" * 64})
        la = c.add_lead("account", "gh", ["L0001"], source_url=a.url)
        lb = c.add_lead("account", "bsky", ["L0001"], source_url=b.url)
        c.add_evidence(la.lead_id, a.url, "source", a.raw)
        c.add_evidence(lb.lead_id, b.url, "source", b.raw)
        self.assertEqual(cross_signals(c, [(a, la), (b, lb)]), 1)
        c.recompute_statuses()
        self.assertEqual(la.status, "verified")
        self.assertEqual(lb.status, "verified")


class TestRecord(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.c = Case.create("John Example", "crime", role="unknown", dob="1985-04-17", location="Frederick, Colorado",
                             base=self.tmp, slug="rec")

    def test_events(self):
        e = crimerecord.event_from_sentence("John Example, 33, was sentenced to five life terms on November 19, 2018 "
                                            "in Weld County District Court.")
        self.assertEqual(e["event"], "sentence")
        self.assertIn("five life terms", e["what"])
        self.assertIn("Weld County District Court", e["where"])
        self.assertEqual(e["when"].year, 2018)
        e = crimerecord.event_from_sentence("Example was charged with first-degree murder on Aug. 20, 2018.")
        self.assertEqual(e["event"], "charge")
        self.assertIn("first-degree murder", e["what"])
        self.assertEqual(crimerecord.event_from_sentence("Example was acquitted by the jury.")["event"], "acquittal")

    def test_identity_matching(self):
        ids = crimerecord.subject_identifiers(self.c)
        # two anchors are needed: location alone or age alone is a possible namesake
        self.assertEqual(crimerecord.identity_match(ids, "John Example of Frederick was arrested.")[0], "namesake?")
        # an age only counts against the date of the source (born 1985-04-17 -> 33 in November 2018)
        self.assertEqual(crimerecord.identity_match(ids, "John Example, 33, of Frederick was arrested.",
                                                    date(2018, 11, 19))[0], "matched")
        self.assertEqual(crimerecord.identity_match(ids, "John Example, 33, was arrested.")[0], "namesake?")
        # retest 4, A2: another state next to the name and nothing tying it to the subject: rejected
        self.assertEqual(crimerecord.identity_match(ids, "John Example was arrested in Ohio.")[0], "mismatch")
        self.assertEqual(crimerecord.identity_match(ids, "John Example, 71, was arrested.")[0], "mismatch")
        self.assertEqual(crimerecord.identity_match(ids, "Someone else was arrested.")[0], "mismatch")

    def test_minor_refused(self):
        c = Case.create("Kid Example", "crime", dob="2015-01-01", base=self.tmp, slug="kid")
        with self.assertRaises(GuardrailError):
            crimerecord.run(c, None, None)

    def test_photo_rights(self):
        self.assertIn("public domain", crimerecord.photo_licence("https://www.fbi.gov/wanted/x"))
        self.assertIn("DO NOT PUBLISH", crimerecord.photo_licence("https://mugshots.com/x"))
        self.assertIn("copyright", crimerecord.photo_licence("https://www.denverpost.com/x"))
        self.assertIn("reuse terms", crimerecord.photo_licence("https://www.weldsheriff.com.gov/x"))

    def test_sheet_only_counts_matched_verified_events(self):
        c = self.c
        raw = {"raw_file": "raw/x.txt", "sha256": "d" * 64, "fetched_at": "now"}
        good = c.add_lead("claim", "John Example was sentenced to life on November 19, 2018.", ["L0001"],
                          source_url="https://www.denverpost.com/a", found_by="record:event",
                          notes="event=sentence; what=sentenced to life; where=; when=2018-11-19; identity=matched")
        c.add_evidence(good.lead_id, good.source_url, "source", raw)
        weak = c.add_lead("claim", "John Example was arrested in Ohio in 2001.", ["L0001"],
                          source_url="https://www.cbsnews.com/b", found_by="record:event",
                          notes="event=arrest; what=; where=Ohio; when=2001-01-01; identity=namesake?")
        c.add_evidence(weak.lead_id, weak.source_url, "source", raw)
        agg = c.add_lead("mention", "Mugshot aggregator listing", ["L0001"], source_url="https://mugshots.com/x",
                         found_by="record:aggregator")
        c.add_evidence(agg.lead_id, agg.source_url, "source", raw)
        c.recompute_statuses()
        self.assertEqual(agg.status, "needs-public-confirm")
        text = crimerecord.write_sheet(c).read_text()
        self.assertIn("**Status:** Convicted", text)
        events = text.split("## Record events")[1].split("## Why")[0]
        self.assertIn("sentenced to life", events)
        self.assertNotIn("Ohio", events)
        self.assertIn("Ohio", text.split("## Possible namesakes")[1])
        self.assertEqual(crimerecord.suggest_role(c), "convicted")


if __name__ == "__main__":
    unittest.main(verbosity=2)
