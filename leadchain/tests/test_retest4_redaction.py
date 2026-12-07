"""Retest 4, A1: the redactor protected the surname "Watts" because the victims share it, so the SUBJECT was shown
as "[victim]" everywhere ("Judge officially sentences [victim] to life in prison"), news pages lost the full name
and failed identity matching, and the redaction scan failed on its own placeholders (exit 3).

Rules tested here:
* every token of the subject's name and aliases is allowlisted and never replaced;
* protected people are redacted by given name ("Shanann", "Shanann Watts", "Shan'ann") or by context ("Mrs. Watts",
  "the victim, Watts"); a bare shared surname in a protected-person pattern is kept and its sentence marked for review;
* the scan never counts placeholders and reports the exact string that failed (console only);
* a case written by the old redactor (subject surname on the redact list) is purged and rebuilt by the lookup;
* a leaked protected name still fails the build.
"""
from __future__ import annotations

import gzip
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import protect  # noqa: E402
from net import html_to_text  # noqa: E402
from store import Case  # noqa: E402
from test_retest3_extractor import LIVE, PAGES, fetcher, read  # noqa: E402

SUBJ = ["Christopher Watts", "Chris Watts", "Christopher Lee Watts"]
# sentences of the kind the live pages carry (the victims' names are in public coverage)
VICTIM_PARA = ("<p>Chris Watts murdered his pregnant wife, Shanann Watts, 34, and their daughters Bella, 4, and "
               "Celeste, 3. Shan'ann was 15 weeks pregnant with a son, Nico. Mrs. Watts had been reported missing "
               "by a friend, Nickole Atkinson. Shanann's father, Frank Rzucek, spoke at the sentencing.</p>")
# the live output of retest 4, as it should have read
HEADLINES = ["Judge officially sentences Chris Watts to life in prison",
             "Christopher Watts will serve 3 life sentences for murdering wife Shanann Watts, 2 daughters",
             "Child killer Christopher Watts arrested unlawfully at large",
             "Wisconsin DOC offender locator: search 'Christopher Watts'"]


def new_case(tmp: Path) -> Case:
    return Case.create("Christopher Watts", "crime", aliases=SUBJ[1:], dob="1985-05-16", location="Frederick, Colorado",
                       role="convicted", base=tmp, slug="watts")


class TestSubjectNeverRedacted(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.c = new_case(self.tmp)
        self.c.clean(VICTIM_PARA)

    def test_headlines_keep_the_subject(self):
        for h in (HEADLINES[0], HEADLINES[2], HEADLINES[3]):
            self.assertEqual(self.c.redact_output(h), h)
        out = self.c.redact_output(HEADLINES[1])
        self.assertTrue(out.startswith("Christopher Watts will serve"), out)
        self.assertIn("wife [victim]", out)
        self.assertNotIn("Shanann", out)

    def test_protected_people_by_given_name_and_context(self):
        out = self.c.redact_output(html_to_text(VICTIM_PARA)[0])
        for name in ("Shanann", "Shan'ann", "Bella", "Celeste", "Nico", "Frank", "Rzucek", "Nickole", "Mrs. Watts"):
            self.assertNotIn(name, out, out)
        self.assertIn("Chris Watts murdered", out)
        self.assertIn("The victim, [victim], was 34", self.c.redact_output("The victim, Watts, was 34"))
        self.assertIn("Mr. Watts pleaded guilty", self.c.redact_output("Mr. Watts pleaded guilty"))
        self.assertIn("Watts's lawyers", self.c.redact_output("Watts's lawyers"))
        self.assertEqual(self.c.redact_output("He said Watts confessed."), "He said Watts confessed.")

    def test_redact_list_never_holds_a_subject_token(self):
        keys = protect.subject_hash_keys(SUBJ)
        self.assertFalse(keys & set(self.c.meta["redact_hashes"]))
        found = protect.detect("Her husband, Watts, killed her. Her husband Christopher Lee Watts confessed.", SUBJ)
        self.assertEqual(found, [])

    def test_ambiguous_bare_surname_is_kept_and_marked(self):
        txt = "Shanann's husband, Watts, was charged with killing the victims."
        out = self.c.clean(txt)
        self.assertIn("Watts", out)
        self.assertTrue(self.c.meta.get("redact_review"), self.c.meta)
        self.assertNotIn("Shanann", " ".join(self.c.meta["redact_review"]))

    def test_scan_ignores_placeholders_and_reports_the_string(self):
        (self.c.dir / "leads.csv").write_text("lead_id,summary\nL0001,[victim] and [child] and [child victim]\n"
                                              "L0002,Christopher Watts sentenced; Chris Watts; Watts\n")
        self.assertEqual(protect.scan(self.c)["leaks"], {})
        (self.c.dir / "record.md").write_text("Bella was 4.")
        res = protect.scan(self.c)
        self.assertEqual(res["leaks"], {"record.md": ["[child]"]})
        self.assertEqual(res["strings"], {"record.md": ["Bella"]})
        self.assertNotIn("strings", self.c.meta["redaction_scan"])   # the name itself is never stored
        with self.assertRaises(protect.RedactionLeak) as cm:
            protect.require_clean(self.c)
        self.assertIn("'Bella'", str(cm.exception))


class TestStoredHtmlCopy(unittest.TestCase):
    """A1.4: the stored HTML copy (raw/html) keeps the subject's name and loses the protected names."""

    def pages(self):
        out = [(p.name, read(p)) for p in sorted(PAGES.glob("*.html"))]
        if LIVE.exists():
            out += [("live/" + p.name, read(p)) for p in sorted(LIVE.glob("*.html.gz"))]
        return out

    def test_fixture_pages_after_redaction(self):
        for name, html in self.pages():
            with self.subTest(page=name):
                tmp = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, tmp, True)
                c = new_case(tmp)
                page = html.replace("</body>", VICTIM_PARA + "</body>", 1) if "</body>" in html else html + VICTIM_PARA
                r = fetcher(c, page.encode()).get("https://www.example-news.com/story")
                stored = gzip.decompress((c.dir / r.raw["html_file"]).read_bytes()).decode()
                text = html_to_text(stored)[0]
                self.assertGreaterEqual(text.count("Watts"), 5, name)
                for prot in ("Shanann", "Bella", "Celeste"):
                    self.assertEqual(stored.count(prot), 0, f"{name}: {prot}")
                    self.assertEqual(r.raw["text"].count(prot), 0, f"{name}: {prot}")
                self.assertNotIn("[victim] to life", text)


class TestOldCaseIsRepaired(unittest.TestCase):
    def test_subject_hashes_purged_and_case_rebuilt(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        c = new_case(tmp)
        c.meta["redact_hashes"] = {protect._h("Watts"): "[victim]", protect._h("Bella"): "[child]"}
        c.add_lead("claim", "[victim] will serve 3 life sentences", parents=["L0001"], source_url="https://www.denverpost.com/a",
                   found_by="news")
        c.save()
        c = Case("watts", tmp)
        self.assertEqual(list(c.meta["redact_hashes"].values()), ["[child]"])
        self.assertTrue(c.meta.get("subject_redaction_damage"))
        self.assertEqual(c.redact_output("Chris Watts and Bella"), "Chris Watts and [child]")
        dest = c.reset_for_rerun("test")
        self.assertTrue(dest.exists() and (dest / "leads.csv").exists())      # nothing deleted
        self.assertTrue(list(c.dir.glob("leads.csv.bak-*")))
        c = Case("watts", tmp)
        self.assertEqual(len(c.leads), 1)
        self.assertNotIn("subject_redaction_damage", c.meta)
        self.assertEqual(c.meta["resets"][0]["reason"], "test")


if __name__ == "__main__":
    unittest.main()
