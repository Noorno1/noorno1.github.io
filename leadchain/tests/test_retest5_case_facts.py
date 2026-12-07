"""Retest 5, F1: the case number (18CR2003), the sentence terms and the facility were stated in verified news text
(Coloradoan, Greeley Tribune, Denver7, CBS) but never credited, and the docket step said "no case number found".

Cause: case facts were learned only from identity-MATCHED pages. The news pages were verified by agreement (their
facts agree with matched sources) but had one identity anchor, so their case number was never learned, and the docket
and DOC steps ran before agreement was even computed.

Fix: a fact stated by two or more independent verified pages is learned as an anchor; the identity pass then matches
those pages on two anchors (name + case number) and only then records and credits their facts. One page alone, or a
page that is only a possible match, teaches nothing."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import crimerecord  # noqa: E402
import discover  # noqa: E402
import identity  # noqa: E402
from net import Fetcher  # noqa: E402
from store import Case  # noqa: E402

PLEA = "Chris Watts pleaded guilty on November 6, 2018 to the murders, avoiding the death penalty in the case."
ARREST = "Chris Watts was arrested on August 15, 2018 after he confessed to police during a polygraph interview."
CASE_NO = ("In case 18CR2003, Judge Marcelo Kopcow sentenced Christopher Watts to five life sentences without the "
           "possibility of parole, plus 48 years for unlawful termination of a pregnancy and 12 years for each of "
           "three counts of tampering with a deceased human body.")
WIKI = ("Christopher Lee Watts (born May 16, 1985) is an American man from Frederick, Colorado. " + PLEA + " " + ARREST +
        " In December 2018 Christopher Watts was moved to Dodge Correctional Institution in Waupun, Wisconsin.")
MATCHED_NEWS = ("Christopher Watts, 33, of Frederick, Colorado appeared in court. " + PLEA + " " + ARREST)


def offline_fetcher(case):
    f = Fetcher(case)
    f._raw_get = lambda url, headers=None, timeout=None: (404, "text/html", b"", url)
    f.robots_allows = lambda u: True
    f.sleep = lambda s: None
    return f


class Builder:
    def __init__(self):
        self.c = Case.create("Christopher Watts", "crime", dob="1985-05-16", location="Frederick, Colorado",
                             base=Path(tempfile.mkdtemp()), slug="w5")
        self.root = min(self.c.leads)
        self.n = 0

    def page(self, url, title, text, status="open", extra_notes=""):
        """A fetched page: raw file, source evidence, the identity verdict of its text, and one claim per sentence."""
        self.n += 1
        raw = f"raw/page{self.n}.txt"
        body = f"{url}\n---\n=== MAIN ARTICLE TEXT ===\n{text}"
        (self.c.dir / "raw").mkdir(exist_ok=True)
        (self.c.dir / raw).write_text(body, encoding="utf-8")
        sha = hashlib.sha256(body.encode()).hexdigest()
        st, why = identity.assess(identity.subject_identifiers(self.c), text, url=url)
        doc = self.c.add_lead("document", title, [self.root], source_url=url, found_by="record:ddg", confidence=0.5,
                              notes=identity.note(st, why) + extra_notes)
        self.c.add_evidence(doc.lead_id, url, "source", {"raw_file": raw, "sha256": sha, "fetched_at": "2026-12-07"},
                            quote=title)
        for s in crimerecord.sentences(text):
            cl = self.c.add_lead("claim", s, [doc.lead_id], source_url=url, found_by="record:ddg", confidence=0.5,
                                 notes=f"identity={st}")
            self.c.add_evidence(cl.lead_id, url, "source", {"raw_file": raw, "sha256": sha,
                                                            "fetched_at": "2026-12-07"}, quote=s)
        if status != "open":
            doc.status = status
        return doc, st


class TestF1CaseFactsFromAgreement(unittest.TestCase):
    def build(self, case_no_pages=("coloradoan.com", "greeleytribune.com")):
        b = Builder()
        b.page("https://en.wikipedia.org/wiki/Watts_family_murders", "Watts family murders", WIKI)
        b.page("https://www.denver7.com/news/2018/11/06/watts-plea", "Watts pleads guilty", MATCHED_NEWS)
        news = []
        for dom in case_no_pages:
            d, st = b.page(f"https://www.{dom}/story/news/2018/11/19/chris-watts-sentenced/",
                           "Chris Watts sentenced", f"{PLEA} {ARREST} {CASE_NO}")
            news.append((d, st))
        return b.c, news

    def test_pages_start_with_one_anchor(self):
        c, news = self.build()
        for d, st in news:
            self.assertNotEqual(st, "matched", "the precondition: the news pages are only possible matches")
        self.assertFalse(identity.subject_identifiers(c)["case_numbers"])

    def test_two_verified_pages_teach_the_case_number_and_terms(self):
        c, news = self.build()
        new = crimerecord.agreement_round(c, offline_fetcher(c))
        ids = identity.subject_identifiers(c)
        self.assertIn("18CR2003", ids["case_numbers"], new)
        self.assertNotIn("no case number found: search the court docket by name + year", discover.completeness(c))
        for d, _ in news:  # name + case number (+ judge): two anchors now
            self.assertEqual(identity.parse_note(c.leads[d.lead_id].notes), "matched", c.leads[d.lead_id].notes)
        c.recompute_statuses()
        ver = [l for l in c.leads.values() if l.status == "verified"]
        self.assertTrue(any("18CR2003" in l.summary for l in ver), "the case-number sentence is credited")
        self.assertTrue(any("48 years" in l.summary and "pregnancy" in l.summary for l in ver))
        self.assertTrue(any("12 years" in l.summary and "tampering" in l.summary for l in ver))
        self.assertTrue(any("five life" in l.summary for l in ver))
        facts = c.meta["case_facts"]
        self.assertIn("48y:pregnan", [identity.fact_sig("sentence_terms", v) for v in facts.get("sentence_terms", [])])

    def test_answer_key_credits_the_case_number(self):
        import check_watts
        c, _ = self.build()
        crimerecord.agreement_round(c, offline_fetcher(c))
        key = json.loads((ROOT / "tests/fixtures/watts_answer_key.json").read_text())
        res = check_watts.evaluate(c, key, pdf_text="")
        for k in ("Case number 2018CR2003", "Plus 48 years (unlawful termination of pregnancy)",
                  "Plus 12 years x3 (tampering with a body)", "Five life terms without parole"):
            self.assertNotIn(k, res["missing"], res["missing"])

    def test_wikipedia_custody_fact_corroborated_by_independent_page(self):
        """Dodge Correctional Institution: Wikipedia (matched, T3) states it; one verified news page states the same
        facility in other words. The Wikipedia fact lead is corroborated and verified; the facility is credited."""
        b = Builder()
        wiki, _ = b.page("https://en.wikipedia.org/wiki/Watts_family_murders", "Watts family murders", WIKI)
        b.page("https://www.denver7.com/news/2018/11/06/watts-plea", "Watts pleads guilty", MATCHED_NEWS)
        b.page("https://www.coloradoan.com/story/news/2018/12/05/chris-watts-moved/", "Chris Watts moved",
               f"{PLEA} {ARREST} Christopher Watts is now held at the Dodge Correctional Institution, a state prison.")
        b.page("https://www.greeleytribune.com/2018/11/19/watts-sentenced/", "Chris Watts sentenced",
               f"{PLEA} {ARREST} Christopher Watts was sentenced in Weld County.")
        crimerecord.learn_facts(b.c, wiki, (b.c.dir / "raw/page1.txt").read_text().split("\n---\n", 1)[-1],
                                b.c.dir / "raw/page1.txt")
        crimerecord.agreement_round(b.c, offline_fetcher(b.c))
        dodge = [l for l in b.c.leads.values() if "fact=facilities" in (l.notes or "")
                 and l.source_url.startswith("https://en.wikipedia.org")]
        self.assertTrue(dodge)
        self.assertEqual(dodge[0].status, "verified", [(e.url, e.kind, e.tier) for e in b.c.evidence_for(dodge[0].lead_id)])
        self.assertTrue(any(e.kind == "corroboration" and "coloradoan" in e.url
                            for e in b.c.evidence_for(dodge[0].lead_id)))

    def test_one_page_alone_teaches_nothing(self):
        c, news = self.build(case_no_pages=("coloradoan.com",))
        crimerecord.agreement_round(c, offline_fetcher(c))
        self.assertFalse(identity.subject_identifiers(c)["case_numbers"],
                         "a case number on one page with one anchor is not taken on its word")

    def test_possible_match_page_is_not_a_fact_source(self):
        b = Builder()
        b.page("https://en.wikipedia.org/wiki/Watts_family_murders", "Watts family murders", WIKI)
        # two pages with the case number but nothing that agrees with a matched source: never verified
        for dom in ("ottawasun.com", "torontosun.com"):
            b.page(f"https://www.{dom}/news/christopher-watts", "Christopher Watts", CASE_NO.replace(
                "In case 18CR2003", "In case 19CR7777"))
        crimerecord.agreement_round(b.c, offline_fetcher(b.c))
        self.assertNotIn("19CR7777", identity.subject_identifiers(b.c)["case_numbers"])

    def test_case_number_forms(self):
        for text in ("The docket, 18CR2003 The People v. Christopher Lee Watts, lists the filings.",
                     "Weld County case No. 18CR2003 was heard on Nov. 19.",
                     "Records filed under 2018CR2003 show the plea."):
            got = identity.facts_in(text, ["Christopher Watts"])
            self.assertTrue(got.get("case_numbers"), text)
            self.assertEqual(identity.fact_sig("case_numbers", got["case_numbers"][0]), "18-cr-2003")

    def test_dob_only_for_the_subject(self):
        names = ["Christopher Watts", "Chris Watts"]
        self.assertEqual(identity.facts_in("Christopher Lee Watts (born May 16, 1985) is an American.", names),
                         {"dob": ["1985-05-16"]})
        self.assertEqual(identity.facts_in("Chris Watts and his daughter Bella, born May 1, 2014, were seen.", names), {})


if __name__ == "__main__":
    unittest.main()
