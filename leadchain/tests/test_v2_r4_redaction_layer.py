"""R4: one redaction layer for every writer, protected names stored as hashes only, URL slugs redacted, and a final
scan of every file in the case folder that fails the run (exit 3)."""
import gzip
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import redaction  # noqa: E402
from guardrails import GuardrailError, check_footprint_allowed  # noqa: E402
from store import Case, safe_append, safe_write  # noqa: E402

PAGE = (ROOT / "tests" / "fixtures" / "pages" / "cbsnews.html").read_text(encoding="utf-8", errors="replace")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.c = Case.create("Jordan Quill Example", "crime", aliases=["Jordan Example"], role="convicted",
                             base=self.tmp, slug="jq")
        self.c.add_person("Marta Roewood", "victim", redact_as="[victim]")
        self.c.save()


class TestHashesOnly(Base):
    def test_case_json_never_holds_the_protected_name(self):
        raw = (self.c.dir / "case.json").read_text()
        self.assertNotIn("Marta", raw)
        self.assertNotIn("Roewood", raw)
        self.assertIn("name_hash", raw)

    def test_footprint_gate_still_refuses_the_victim(self):
        with self.assertRaisesRegex(GuardrailError, "victim"):
            check_footprint_allowed(self.c.meta, "Marta Roewood")

    def test_old_case_json_is_hashed_on_load(self):
        meta = json.loads((self.c.dir / "case.json").read_text())
        meta["protected"].append({"name": "Olek Brandvik", "role": "witness", "redact_as": "[witness]"})
        (self.c.dir / "case.json").write_text(json.dumps(meta))
        c = Case("jq", self.tmp)
        c.save()
        self.assertNotIn("Olek", (c.dir / "case.json").read_text())
        self.assertEqual(c.redact_output("Olek Brandvik testified."), "[witness] testified.")


class TestEveryWriter(Base):
    def test_text_and_url_slugs(self):
        out = redaction.text(self.c, "Marta Roewood died. See https://news.example.com/2019/marta-roewood-case/ "
                                     "and https://news.example.com/jordan-quill-example-sentenced")
        self.assertNotIn("Marta", out)
        self.assertNotIn("marta", out)
        self.assertIn("redacted-redacted-case", out)
        self.assertIn("jordan-quill-example-sentenced", out)  # the subject is never redacted

    def test_leads_csv_requests_log_and_tape_index(self):
        self.c.add_lead("claim", "Report on the case", ["L0001"],
                        source_url="https://news.example.com/marta_roewood_obituary.html", found_by="news")
        self.c.save()
        safe_append(self.c.raw_dir / "requests.log", "GET https://news.example.com/marta%20roewood 200")
        safe_append(self.c.raw_dir / "tape" / "index.jsonl", json.dumps({"url": "https://x.example/Marta-Roewood"}))
        for p in ("leads.csv", "raw/requests.log", "raw/tape/index.jsonl"):
            t = (self.c.dir / p).read_text().lower()
            self.assertNotIn("roewood", t, p)

    def test_redacted_html_copy_of_a_fixture_page(self):
        from net import redact_html
        page = PAGE.replace("</body>", '<p>Marta Roewood was named.</p><a href="/news/marta-roewood-update/">x</a>'
                                       "</body>")
        out = redact_html(self.c, page)
        self.assertNotIn("roewood", out.lower())

    def test_backups_are_redacted(self):
        p = self.c.dir / "notes.md"
        safe_write(p, "first version")
        p.write_text("Marta Roewood (written around the layer, as an old version did)")
        safe_write(p, "second version")
        for b in self.c.dir.glob("notes.md.bak-*"):
            self.assertNotIn("Roewood", b.read_text())

    def test_briefs_go_through_the_layer(self):
        import briefs
        path = briefs.write_scribe_brief(self.c) if hasattr(briefs, "write_scribe_brief") else None
        if path:
            self.assertNotIn("Roewood", Path(path).read_text())


class TestFinalScan(Base):
    def test_scan_finds_a_planted_leak_anywhere_and_reredact_fixes_it(self):
        deep = self.c.dir / "raw" / "html"
        deep.mkdir(parents=True, exist_ok=True)
        (deep / "x.html.gz").write_bytes(gzip.compress(b"<p>Marta Roewood</p>"))
        (self.c.dir / "raw" / "tape").mkdir(parents=True, exist_ok=True)
        (self.c.dir / "raw" / "tape" / "index.jsonl").write_text('{"url": "https://n.example/marta-roewood"}\n')
        res = redaction.final_scan(self.c)
        self.assertIn("raw/html/x.html.gz", res["leaks"])
        self.assertIn("raw/tape/index.jsonl", res["leaks"])
        self.assertGreaterEqual(redaction.reredact_folder(self.c), 2)
        self.assertEqual(redaction.final_scan(self.c)["leaks"], {})

    def test_clean_case_passes(self):
        self.assertEqual(redaction.final_scan(self.c)["leaks"], {})


if __name__ == "__main__":
    unittest.main()
