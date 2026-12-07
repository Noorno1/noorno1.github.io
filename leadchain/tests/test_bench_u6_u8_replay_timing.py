"""U6 (generic replay into cases/<slug>-replay/, exact lead parity) and U8 (per-stage timings, a time cut that a
replay repeats). Offline: the simulated Watts network for a record lookup and a fixture website for a prospect."""
from __future__ import annotations

import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import bench_replay  # noqa: E402
import config  # noqa: E402
import identity  # noqa: E402
import timing  # noqa: E402
import watts_sim  # noqa: E402
from llm import LLM  # noqa: E402
from store import Case  # noqa: E402
from test_retest4_pipeline import fake_fetcher  # noqa: E402
from test_retest5_replay import FakeQwen  # noqa: E402


def quiet(fn, *a, **k):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*a, **k)
    return rc, out.getvalue(), err.getvalue()


class TestRecordReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp())
        err = io.StringIO()
        with mock.patch.object(config, "CASES_DIR", cls.base), redirect_stderr(err):
            cls.case, cls.stats = watts_sim.run(cls.base, llm=FakeQwen(), tape=True)
        cls.err = err.getvalue()
        identity.RUN_DATE = None

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, True)

    def test_replay_is_identical_and_lands_in_slug_replay(self):
        rc, out, _ = quiet(bench_replay.replay, self.case.slug, base=self.base)
        self.assertEqual(rc, 0, out[-3000:])
        self.assertIn("replay parity: IDENTICAL", out)
        self.assertIn("prompts not on the tape: 0", out)
        self.assertTrue((self.base / f"{self.case.slug}-replay" / "record.md").exists())
        rc2, out2, _ = quiet(bench_replay.replay, self.case.slug, base=self.base)  # an old replay is moved aside
        self.assertEqual(rc2, 0)
        self.assertTrue(list(self.base.glob(f"{self.case.slug}-replay.bak-*")), out2)

    def test_save_fixtures_bundle_replays_anywhere(self):
        import save_fixtures
        out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out, True)
        with mock.patch.object(config, "CASES_DIR", self.base):
            self.assertTrue(save_fixtures.case_domains(self.base / self.case.slug))
            rc, txt, _ = quiet(save_fixtures.main, ["--case", self.case.slug, "--bundle", "--out",
                                                    str(out / self.case.slug)])
        self.assertEqual(rc, 0, txt)
        self.assertTrue((out / self.case.slug / "raw" / "tape" / "index.jsonl").exists())
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        rc, txt, _ = quiet(bench_replay.replay, str(out / self.case.slug), base=work)
        self.assertEqual(rc, 0, txt[-3000:])
        self.assertTrue((work / f"{self.case.slug}-replay" / "case.json").exists())

    def test_stage_timings_printed_and_kept(self):
        t = self.case.meta["timings"]["record"]
        self.assertEqual(t["limit_s"], config.CRIME_TIME_LIMIT)
        for stage in ("search", "pages", "court documents", "record sheet"):
            self.assertIn(stage, t["stages"])
        self.assertIn("[time] record · pages:", self.err)
        self.assertIn("[time] record total:", self.err)

    def test_case_without_tape_is_refused(self):
        c = Case.create("Nobody Here", "crime", base=self.base, slug="no-tape")
        rc, out, _ = quiet(bench_replay.replay, c.slug, base=self.base)
        self.assertEqual(rc, 2)
        self.assertIn("no replay tape", out)


class TestTimeCut(unittest.TestCase):
    def test_time_cut_is_recorded_and_replayed(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        err = io.StringIO()
        with mock.patch.object(config, "CASES_DIR", base), mock.patch.object(timing.Clock, "past", lambda s, x: True), \
                redirect_stderr(err):
            c, _ = watts_sim.run(base, slug="cut", llm=FakeQwen(), tape=True)
        identity.RUN_DATE = None
        self.assertEqual(c.meta["time_cut"]["pages_read"], 0)
        self.assertEqual(c.meta["record_budget"], 0)
        self.assertIn("no more pages are fetched", err.getvalue())
        rc, out, _ = quiet(bench_replay.replay, "cut", base=base)  # the replay is fast, but stops where live did
        self.assertEqual(rc, 0, out[-3000:])


class TestProspectReplay(unittest.TestCase):
    def test_expand_run_replays_identically(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        from expand import expand
        page = (b"<html><head><title>Harbor Dental Clinic - About</title></head><body><main><p>Harbor Dental Clinic "
                b"in Example City offers implants and orthodontics. Dr. Sam Rivera is the clinic's medical director. "
                + b"We welcome new patients. " * 30 + b"</p></main></body></html>")
        with mock.patch.object(config, "CASES_DIR", base):
            c = Case.create("Sam Rivera", "sales-prospect", company="Harbor Dental Clinic", domain="harbordental.example",
                            location="Example City", base=base, slug="harbor")
            # `./lc new-case ... --profile sales-prospect` then `./lc expand`: a fresh case (root lead only)
            f = fake_fetcher(c, {"harbordental.example": (200, "text/html", page)})
            quiet(expand, c, LLM(enabled=False), depth_cap=2, budget=5, usernames=False, tape=True, fetcher=f)
        c = Case("harbor", base)
        self.assertIn("expand", c.meta["timings"])
        self.assertEqual(c.meta["timings"]["expand"]["limit_s"], config.PROSPECT_TIME_LIMIT)
        self.assertEqual(c.meta["expand_params"]["budget"], 5)
        rc, out, _ = quiet(bench_replay.replay, "harbor", base=base)
        self.assertEqual(rc, 0, out[-3000:])
        self.assertIn("IDENTICAL", out)


if __name__ == "__main__":
    unittest.main()
