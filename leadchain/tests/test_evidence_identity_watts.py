"""lc evidence, identity and the Watts acceptance check.

Identity: an item about a Christopher Watts in Ontario or another US state is namesake?/not-subject; Colorado /
Weld County with case 2018CR2003 is matched; a sentence end followed by the name again is not a middle name.
tools/check_watts_evidence.py: passes offline; fails on a protected name, another Christopher Watts counted as the
subject, or a download without a public-record status; replay gives the live counts.
"""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import check_watts_evidence as cwe  # noqa: E402
import config  # noqa: E402
import evidence_sim as sim  # noqa: E402
import identity  # noqa: E402
from evidence import core  # noqa: E402
from evidence.base import judge  # noqa: E402
from evidence.model import COLUMNS, Catalog, Item  # noqa: E402
from store import Case  # noqa: E402

ENV = {"LEADCHAIN_ENV_FILE": "/nonexistent/.env", "COURTLISTENER_TOKEN": "",
       "YOUTUBE_API_KEY": "AIzaTESTKEYTESTKEYTESTKEYTESTKEYTESTKE"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = mock.patch.object(config, "CASES_DIR", self.tmp)
        self.p.start()
        self.e = mock.patch.dict(os.environ, ENV)
        self.e.start()
        self.c = sim.make_case(self.tmp)

    def tearDown(self):
        self.e.stop()
        self.p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestIdentity(Base):
    def item(self, title, context="", **k):
        return judge(self.c, Item("press", title, k.pop("url", "https://example.org/a"), "x", "archive",
                                  context=context, **k))

    def test_ontario_and_other_state(self):
        on = self.item("Child killer Christopher Watts arrested unlawfully at large",
                       "Peterborough, Ontario: police arrested Christopher Watts, who was unlawfully at large.")
        self.assertIn(on.identity_status, ("namesake?", "not-subject"))
        oh = self.item("Christopher Watts, 52, of Akron, Ohio, spoke at the council meeting")
        self.assertEqual(oh.identity_status, "not-subject")
        tx = self.item("Christopher Watts indicted in Travis County, Texas",
                       "A grand jury in Austin, Texas indicted Christopher Watts on fraud counts.")
        self.assertIn(tx.identity_status, ("namesake?", "not-subject"))

    def test_colorado_weld_case_number_matches(self):
        m = self.item("People v. Christopher Lee Watts, 2018CR2003", "District Court, Weld County, Colorado.")
        self.assertEqual(m.identity_status, "matched")
        court = judge(self.c, Item("filing", "Sentencing Order", "https://www.courts.state.co.us/x/2018CR2003/s.pdf",
                                   "Colorado Judicial Branch", "statecourt", case_number="2018CR2003",
                                   agency_or_court="Weld County District Court"))
        self.assertEqual(court.identity_status, "matched")  # listed by the court under the subject's case number

    def test_name_only_is_namesake(self):
        self.assertEqual(self.item("Christopher Watts interview").identity_status, "namesake?")

    def test_sentence_end_is_not_a_middle_name(self):
        spans, mids, _ = identity.name_spans("1999: Christopher Watts. Christopher Watts spoke",
                                             ["Christopher Watts", "Christopher Lee Watts"])
        self.assertEqual((len(spans), mids), (2, set()))
        self.assertEqual(identity.name_spans("Christopher J. Watts", ["Christopher Lee Watts"])[1], {"j"})

    def test_namesake_noise_counted_never_listed(self):
        """retest 5, G3: another Christopher Watts (Akron, Ohio, 1999) carries no anchor of the case: not listed
        anywhere, counted in the manifest."""
        f = sim.fetcher(self.c)
        core.discover(self.c, ["archive"], 5, None, f)
        self.assertFalse([i for i in core.list_items(self.c) if "akron" in i.url])
        self.assertNotIn("Akron", (self.c.dir / "EVIDENCE.md").read_text())
        man = json.loads((self.c.dir / "manifest.json").read_text())
        self.assertGreaterEqual(man["noise_not_listed"]["total"], 1)
        self.assertGreaterEqual(man["noise_not_listed"]["by_source"]["archive"], 1)


class TestCheckWattsEvidence(Base):
    def run_check(self, c):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cwe.show(Case(c.slug))
        return code, out.getvalue()

    def discover(self):
        f = sim.fetcher(self.c)
        core.discover(self.c, None, 40, None, f)
        return f

    def test_offline_passes(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cwe.offline(self.tmp / "offline", saved=False)  # the same whether or not saved answers exist
        txt = out.getvalue()
        self.assertEqual(code, 0, txt)
        self.assertIn("simulated network", txt)
        self.assertIn("matched items per kind:", txt)
        self.assertIn("expected, not found:", txt)
        n = int(txt.split("source types with matched items: ")[1].split()[0])
        self.assertGreaterEqual(n, 4)

    def test_offline_on_saved_answers_when_present(self):
        if not (cwe.SAVED / "index.json").exists():
            self.skipTest("no saved real answers yet (tools/save_fixtures.py --evidence on the Mac)")
        out = io.StringIO()
        with redirect_stdout(out):
            cwe.offline(self.tmp / "saved", saved=True)
        self.assertIn("saved real answers", out.getvalue())

    def _edit(self, fn):
        cat = Catalog(self.c)
        fn(cat)
        cat.save()

    def test_fails_on_protected_name(self):
        self.discover()
        p = self.c.dir / "EVIDENCE.md"
        p.write_text(p.read_text() + "\nShanann\n")
        code, txt = self.run_check(self.c)
        self.assertEqual(code, 1)
        self.assertIn("FAIL  no protected name", txt)

    def test_fails_on_another_christopher_watts(self):
        self.discover()

        def plant(cat):
            it = next(i for i in cat.items.values() if i.source_type == "archive")
            it.title, it.identity_status = "Christopher Watts, of Akron, Ohio: council minutes", "matched"
        self._edit(plant)
        code, txt = self.run_check(self.c)
        self.assertEqual(code, 1)
        self.assertIn("FAIL  no other Christopher Watts", txt)

    def test_fails_on_download_without_public_record_status(self):
        f = self.discover()

        def plant(cat):
            yt = next(i for i in cat.items.values() if i.public_record_status == "copyrighted-third-party")
            p = self.c.dir / "evidence" / "raw" / "planted.mp4"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x")
            import hashlib
            yt.sha256, yt.local_path = hashlib.sha256(b"x").hexdigest(), "evidence/raw/planted.mp4"
        self._edit(plant)
        code, txt = self.run_check(self.c)
        self.assertEqual(code, 1)
        self.assertIn("FAIL  downloads only for public records", txt)

    def test_replay_parity(self):
        self.discover()
        out = io.StringIO()
        with redirect_stdout(out):
            code = cwe.replay(self.c.slug, self.tmp / "replay")
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("replay parity (live vs replay): OK", out.getvalue())

    def test_missing_case(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cwe.main(["no-such-case"]), 2)
        self.assertIn("Run ./lc lookup", out.getvalue())

    def test_csv_has_all_fields(self):
        self.discover()
        with (self.c.dir / "evidence_items.csv").open() as fh:
            self.assertEqual(csv.DictReader(fh).fieldnames, COLUMNS)
        for i in Catalog(self.c).items.values():
            self.assertTrue(i.use_notes, i.item_id)  # use_notes is required


class TestSaveEvidenceFixtures(Base):
    def test_saves_recorded_answers_without_overwriting(self):
        import save_fixtures
        core.discover(self.c, None, 40, None, sim.fetcher(self.c))
        out = self.tmp / "fx"
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(save_fixtures.main(["--case", self.c.slug, "--evidence", "--out", str(out)]), 0)
            self.assertEqual(save_fixtures.main(["--case", self.c.slug, "--evidence", "--out", str(out)]), 1)
        txt = buf.getvalue()
        self.assertIn("wrote", txt)
        idx = out / "index.json"
        idx.write_text(idx.read_text() + " ")  # an older copy: kept unless --refresh
        buf = io.StringIO()
        backups = self.tmp / "bk"
        with redirect_stdout(buf), mock.patch.object(save_fixtures, "BACKUP", backups):
            save_fixtures.main(["--case", self.c.slug, "--evidence", "--out", str(out)])
            self.assertIn("not overwritten", buf.getvalue())
            save_fixtures.main(["--case", self.c.slug, "--evidence", "--out", str(out), "--refresh"])
        self.assertTrue(list(backups.rglob("index.json.bak-*")))
        self.assertFalse(list(out.glob("*.bak-*")))
        self.assertTrue((out / "index.json").exists())
        for p in out.iterdir():
            self.assertNotIn("AIzaTESTKEY", p.read_text())
            self.assertNotIn("Shanann", p.read_text())  # recorded answers are redacted
        # and the saved answers replay to the same catalog
        c2 = sim.make_case(self.tmp, slug="replayed")
        f = sim.fetcher(c2)
        f._raw_get = core.replay_get(out)
        core.discover(c2, None, 40, None, f, record=False)
        self.assertEqual(core.counts(c2), core.counts(self.c))


class TestLookupEvidenceFlag(Base):
    def test_lookup_evidence_catalogs_without_downloading(self):
        import argparse

        import crimerecord
        import leadchain
        rec = sim.Recorder()
        real = __import__("net").Fetcher

        def fake(case, offline=False):
            f = real(case)
            f._raw_get, f.robots_allows, f.sleep = rec, (lambda u: True), (lambda s: None)
            return f

        def fake_job(c, llm, budget):
            crimerecord.write_sheet(c)
            return {}
        a = argparse.Namespace(name="Christopher Watts", alias=["Chris Watts"], dob="1985-05-16", age_range="",
                               location="Frederick, Colorado", country="", case_number=[], footprint=False, budget=5,
                               vault=None, no_obsidian=True, no_llm=True, court=None, judge=None, facility=None,
                               custody=None, custody_state=None, sentence=None, slug=self.c.slug, evidence=True,
                               evidence_budget=40)
        with mock.patch.object(leadchain, "_record_job", fake_job), mock.patch.object(leadchain, "_dossier",
                                                                                     lambda c: None), \
                mock.patch("net.Fetcher", fake), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):  # exit 4: the faked record job verified nothing
                leadchain.cmd_lookup(a)
        self.assertIn("identity-matched, nothing downloaded", err.getvalue())
        self.assertTrue((self.c.dir / "EVIDENCE.md").exists())
        self.assertFalse(list((self.c.dir / "evidence").glob("raw/*")))


class TestCLI(Base):
    def test_evidence_commands(self):
        import leadchain
        rec = sim.Recorder()
        real = __import__("net").Fetcher

        def fake(case, offline=False):
            f = real(case)
            f._raw_get, f.robots_allows, f.sleep = rec, (lambda u: True), (lambda s: None)
            return f
        with mock.patch("net.Fetcher", fake), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(leadchain.main(["evidence", "discover", self.c.slug, "--budget", "40", "--no-llm"]), 0)
            self.assertEqual(leadchain.main(["evidence", "list", self.c.slug, "--kind", "bodycam"]), 0)
            items = core.list_items(Case(self.c.slug))
            order = next(i.item_id for i in items if "Sentencing" in i.title and i.licence == "public-domain"
                         and i.source_type == "statecourt")
            link_only = next(i.item_id for i in items if i.licence == "unknown" and i.file_type in ("video", "mp4"))
            self.assertEqual(leadchain.main(["evidence", "fetch", self.c.slug, order, link_only]), 0)
            self.assertEqual(leadchain.main(["evidence", "pack", self.c.slug]), 0)
            self.assertEqual(leadchain.main(["evidence", "request-draft", self.c.slug, "Weld County District Attorney",
                                             "--items", "E0001"]), 0)
        txt = out.getvalue()
        self.assertIn("bodycam", txt)
        self.assertIn(f"{order}: downloaded", txt)
        self.assertIn(f"{link_only}: not downloaded", txt)
        self.assertIn("DRAFT written (not sent)", txt)
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as e:
                leadchain.main(["evidence", "discover", self.c.slug, "--sources", "pimeyes"])
        self.assertEqual(e.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
