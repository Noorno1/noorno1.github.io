"""Tests for the case file PDF (dossier.pdf), namesake handling in reports, and date parsing (offline)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from extract import parse_date  # noqa: E402
from store import Case  # noqa: E402

try:
    import dossier  # noqa: E402
except ImportError:  # reportlab missing
    dossier = None

RAW = {"raw_file": "raw/0001.txt", "sha256": "a" * 64, "fetched_at": "2026-12-01T10:00:00Z"}


def _png(path: Path):
    from PIL import Image
    Image.new("RGB", (120, 150), (120, 130, 140)).save(path)


def make_case(base: Path) -> Case:
    c = Case.create("Jordan Exämple", "crime", case_name="Demo <case> & file", dob="1985-04-17",
                    location="Frederick, Colorado", role="convicted", base=base, slug="dz")
    c.meta["protected"] = [{"name": "Alex Exämple", "role": "victim", "redact_as": "[victim]"}]
    good = c.add_lead("claim", "Jordan Exämple was sentenced to life on November 19, 2018 <b>in</b> court.", ["L0001"],
                      source_url="https://www.denverpost.com/a", found_by="record:event",
                      notes="event=sentence; what=life; where=Weld County District Court; when=2018-11-19; identity=matched")
    c.add_evidence(good.lead_id, good.source_url, "source", RAW)
    ns = c.add_lead("claim", "A Jordan Exämple was arrested in Ohio on August 15, 2001.", ["L0001"],
                    source_url="https://www.cbsnews.com/b", found_by="record:event",
                    notes="event=arrest; what=; where=Ohio; when=2001-08-15; identity=namesake?")
    c.add_evidence(ns.lead_id, ns.source_url, "source", {**RAW, "sha256": "b" * 64})
    (c.dir / "media").mkdir(exist_ok=True)
    for name, url, lic, ident in (("p1.png", "https://www.justice.gov/x", "US federal government work: public domain.", "matched"),
                                  ("p2.png", "https://mugshots.com/x", "Aggregator copy: DO NOT PUBLISH.", "unconfirmed")):
        _png(c.dir / "media" / name)
        m = c.add_lead("media", f"Photo from {url}", ["L0001"], source_url=url, found_by="record:photo",
                       notes=f"license={lic}; file=media/{name}; image_url={url}/i.jpg; sha256=x; dhash=y; identity={ident}")
        c.add_evidence(m.lead_id, url, "source", {**RAW, "sha256": name[:2] * 32})
    c.add_lead("account", "GitHub account @jex — Ελληνικά, Русский, 中文, عربى", ["L0001"],
               source_url="https://github.com/jex", found_by="footprint")
    c.recompute_statuses()
    c.save()
    return c


@unittest.skipIf(dossier is None, "reportlab not installed")
class TestDossier(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.c = make_case(self.tmp)

    def test_pdf_is_written_and_complete(self):
        path = dossier.write(self.c)
        data = path.read_bytes()
        self.assertTrue(data.startswith(b"%PDF"))
        pages = len(re.findall(rb"/Type /Page\b", data))
        self.assertGreaterEqual(pages, 8)
        self.assertEqual(path, self.c.dir / "dossier.pdf")

    def test_rewrite_backs_up_and_never_deletes(self):
        dossier.write(self.c)
        dossier.write(self.c)
        self.assertTrue(list(self.c.dir.glob("dossier.pdf.bak-*")))

    def test_namesake_is_not_a_fact_and_aggregator_not_on_cover(self):
        d = dossier.Dossier(self.c)
        lead, kv, _ = d.cover_photo()
        self.assertIn("justice.gov", lead.source_url)
        from report import is_fact
        facts = [l.summary for l in self.c.leads.values() if l.status == "verified" and is_fact(l)]
        self.assertTrue(any("sentenced" in f for f in facts))
        self.assertFalse(any("Ohio" in f for f in facts))

    def test_text_is_escaped(self):
        self.assertEqual(dossier.t("a <b> & c"), "a &lt;b&gt; &amp; c")

    def test_cli_report_and_dossier(self):
        env = dict(os.environ, LEADCHAIN_CASES=str(self.tmp))
        p = subprocess.run([sys.executable, str(ROOT / "leadchain.py"), "report", "dz", "--no-obsidian"],
                           env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((self.c.dir / "dossier.pdf").exists())
        html = (self.c.dir / "graph.html").read_text()
        self.assertIn('href="dossier.pdf"', html)
        self.assertIn('download="dz-case-file.pdf"', html)
        out = self.tmp / "copy.pdf"
        p = subprocess.run([sys.executable, str(ROOT / "leadchain.py"), "dossier", "dz", "--out", str(out)],
                           env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(out.read_bytes().startswith(b"%PDF"))
        report = (self.c.dir / "report.md").read_text()
        safe = report.split("## Channel-safe facts")[1].split("## Timeline")[0]
        self.assertIn("sentenced", safe)
        self.assertNotIn("Ohio", safe)


class TestDates(unittest.TestCase):
    def test_month_names_containing_suffix_letters(self):
        for s, want in (("August 15, 2018", (2018, 8, 15)), ("21st August 2018", (2018, 8, 21)),
                        ("Aug. 20, 2018", (2018, 8, 20)), ("August 1st, 2018", (2018, 8, 1)),
                        ("23rd Feb 2020", (2020, 2, 23)), ("Sept. 3, 2019", (2019, 9, 3))):
            d = parse_date(s)
            self.assertIsNotNone(d, s)
            self.assertEqual((d.year, d.month, d.day), want, s)


if __name__ == "__main__":
    unittest.main(verbosity=2)
