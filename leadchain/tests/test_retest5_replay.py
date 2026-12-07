"""Retest 5, F5: replay parity was live 44 verified vs replay 39. Causes: Qwen's answers were not recorded (the
replay judged with heuristics), search/archive answers that were not stored as pages were missing, the replay used
another budget (120 vs 40) and switched the main-article extractor off, "today" moved between the runs, and a CDX
filter was built from a set (its order, so its URL, changed between processes).

Fix: a live lookup records a tape (raw/tape/index.jsonl: every answer, redacted, every error and refusal, in order;
raw/tape/llm.jsonl: Qwen's answers), its run date, budget and extractor. The replay answers only from the tape."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import check_watts  # noqa: E402
import config  # noqa: E402
import identity  # noqa: E402
import watts_sim  # noqa: E402
from llm import LLM, ReplayLLM, tape_key  # noqa: E402
from store import Case  # noqa: E402


class FakeQwen(LLM):
    """A deterministic stand-in for Qwen whose judgement differs from the heuristics on purpose: about one passage in
    four is judged not relevant (by a hash of the passage). A replay without its answers cannot match the live run."""

    def __init__(self):
        super().__init__(enabled=True, max_wait=0)
        self.ready = True

    def _post(self, payload):
        user = payload["messages"][1]["content"]
        system = payload["messages"][0]["content"]
        if "judge relevance" in system:
            h = int(hashlib.sha256(user.encode()).hexdigest(), 16)
            rel = h % 4 != 0
            ans = json.dumps({"relevant": rel, "score": 0.9 if rel else 0.1, "reason": "fake qwen"})
        else:
            ans = "Fake summary: " + " ".join(user.split()[:12])
        return {"choices": [{"message": {"content": ans}}]}


class TestReplayTape(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp())
        with mock.patch.object(config, "CASES_DIR", cls.base):
            cls.case, _ = watts_sim.run(cls.base, llm=FakeQwen(), tape=True)
        identity.RUN_DATE = None

    def replay(self, case_dir):
        work = Path(tempfile.mkdtemp())
        out = io.StringIO()
        with redirect_stdout(out):
            self.rc = check_watts.replay(case_dir, work=work)
        with mock.patch.object(config, "CASES_DIR", work):
            r = Case(self.case.slug)
        return r, out.getvalue()

    def test_tape_recorded(self):
        tape = self.case.dir / "raw" / "tape"
        self.assertTrue((tape / "index.jsonl").stat().st_size > 0)
        lines = [json.loads(x) for x in (tape / "llm.jsonl").read_text().splitlines()]
        self.assertTrue(lines, "Qwen's answers are on the tape")
        self.assertEqual(self.case.meta["record_budget"], 40)
        self.assertEqual(self.case.meta["extractor"], "builtin")
        self.assertTrue(self.case.meta["run_date"])

    def test_replay_matches_live_exactly(self):
        r, out = self.replay(self.case.dir)
        live = check_watts.counts(l.status for l in self.case.leads.values())
        self.assertEqual(check_watts.counts(l.status for l in r.leads.values()), live, out[-3000:])
        self.assertIn("OK", out.split("replay parity")[1].splitlines()[0], out[-3000:])
        self.assertIn("prompts not on the tape: 0", out)
        self.assertEqual(self.rc, 0, "check_watts --replay must PASS")
        self.assertEqual(len(r.leads), len(self.case.leads), out[-2000:])
        self.assertEqual({l.lead_id: l.status for l in r.leads.values()},
                         {l.lead_id: l.status for l in self.case.leads.values()})

    def test_without_qwen_tape_the_replay_differs(self):
        """Proof that the LLM tape matters: the same capture without llm.jsonl replays with heuristics."""
        import shutil
        copy = Path(tempfile.mkdtemp()) / self.case.dir.name
        shutil.copytree(self.case.dir, copy)
        (copy / "raw" / "tape" / "llm.jsonl").rename(copy / "raw" / "tape" / "llm.jsonl.off")
        r, out = self.replay(copy)
        self.assertNotEqual({l.lead_id: (l.status, l.summary) for l in r.leads.values()},
                            {l.lead_id: (l.status, l.summary) for l in self.case.leads.values()})

    def test_tape_holds_no_protected_name(self):
        import protect
        self.assertTrue(self.case.meta.get("redact_hashes"))
        res = protect.scan(self.case)
        tape = [n for n in res["checked"] if n.startswith("raw/tape/")]
        self.assertTrue(tape, "the tape is scanned")
        self.assertFalse({k: v for k, v in res["leaks"].items() if k.startswith("raw/tape/")}, res["strings"])

    def test_run_date_is_used(self):
        ids = identity.subject_identifiers(self.case)
        identity.RUN_DATE = __import__("datetime").date(2019, 1, 1)
        try:
            self.assertEqual(identity.today().isoformat(), "2019-01-01")
            self.assertTrue(identity.current_age_fits(ids, 33))   # 33 on 2019-01-01, not today
        finally:
            identity.RUN_DATE = None

    def test_prompt_key_survives_redaction(self):
        c = self.case
        hashes = c.meta.get("redact_hashes") or {}
        # the same prompt before and after redaction has one key
        raw = "Subject: Christopher Watts\nPassage: Chris Watts appeared in court in Greeley today."
        self.assertEqual(tape_key(c, "sys", raw), tape_key(c, "sys", c.clean(raw)))


if __name__ == "__main__":
    unittest.main()
