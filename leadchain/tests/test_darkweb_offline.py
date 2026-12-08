"""Section D6: the dark-web module, OFFLINE with recorded fixtures only (the build never runs against live Tor).

Off by default; refuses without proven isolation, with a cloud LLM key, or for a subject that is not allow-listed;
never queries a protected person; drops leak/dump/dox/market pages logging only "blocked: <category>"; a prohibited
category aborts the run and purges its data; kept findings are T4, needs-public-confirm, found_by=robin and never
verified."""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "robin_safe"))

import config  # noqa: E402
import darkweb  # noqa: E402
import prove_isolation  # noqa: E402
from guardrails import GuardrailError, check_url  # noqa: E402
from store import Case  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "darkweb"
REAL_CLOUD_KEYS_SET = darkweb.cloud_keys_set
NAME = "Jordan Quill Example"


def records(name: str) -> list[dict]:
    return [json.loads(x) for x in (FX / name).read_text().splitlines() if x.strip()]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.robin = self.tmp / "robin"
        (self.robin / "output").mkdir(parents=True)
        self.allow = self.tmp / "allow.txt"
        self.allow.write_text(f"# test\n{NAME}\n")
        self.c = Case.create(NAME, "crime", aliases=["Jordan Example"], role="convicted", base=self.tmp, slug="x")
        self.patches = [mock.patch.object(config, "DARKWEB_ENABLED", True),
                        mock.patch("robin_hook.robin_available", lambda: True),
                        mock.patch.object(darkweb, "ALLOWLIST", self.allow),
                        mock.patch.object(darkweb, "cloud_keys_set", lambda: [])]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def run_dw(self, fixture="results_ok.jsonl", isolation=(True, ["isolation: PASS"])):
        self.seen_queries = []

        def runner(queries, budget, run_dir):
            self.seen_queries = list(queries)
            self.run_dir = run_dir
            (run_dir / "results.jsonl").write_text((FX / fixture).read_text())
            return records(fixture)
        return darkweb.run(self.c, budget=6, runner=runner, isolation=lambda: isolation, robin_dir=self.robin)


class TestGates(Base):
    def test_off_by_default(self):
        with mock.patch.object(config, "DARKWEB_ENABLED", False):
            with self.assertRaisesRegex(GuardrailError, "off"):
                self.run_dw()

    def test_shipped_default_is_off(self):
        import importlib
        env = {k: v for k, v in os.environ.items() if k != "LEADCHAIN_DARKWEB"}
        with mock.patch.dict(os.environ, env, clear=True):
            fresh = importlib.reload(config)
            try:
                self.assertFalse(fresh.DARKWEB_ENABLED)
            finally:
                importlib.reload(config)

    def test_needs_robin(self):
        with mock.patch("robin_hook.robin_available", lambda: False):
            with self.assertRaisesRegex(GuardrailError, "not found"):
                self.run_dw()

    def test_cloud_key_refused_by_name_never_value(self):
        with mock.patch.object(darkweb, "cloud_keys_set", lambda: ["OPENAI_API_KEY"]):
            with self.assertRaises(GuardrailError) as cm:
                self.run_dw()
        self.assertIn("OPENAI_API_KEY", str(cm.exception))

    def test_cloud_keys_detected_from_env(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-not-a-real-key"}):
            found = REAL_CLOUD_KEYS_SET()
        self.assertIn("ANTHROPIC_API_KEY", found)
        self.assertNotIn("sk-not-a-real-key", " ".join(found))

    def test_isolation_must_pass(self):
        with self.assertRaisesRegex(GuardrailError, "prove_isolation failed"):
            self.run_dw(isolation=(False, ["FAIL: read-only root filesystem"]))

    def test_subject_must_be_allow_listed_and_convicted(self):
        self.allow.write_text("Somebody Else\n")
        with self.assertRaisesRegex(GuardrailError, "allow-list"):
            self.run_dw()
        self.allow.write_text(NAME + "\n")
        self.c.meta["subject"]["role"] = "unknown"
        with self.assertRaisesRegex(GuardrailError, "charged or convicted"):
            self.run_dw()

    def test_protected_names_never_queried(self):
        self.c.meta["protected"] = [{"name": "Jordan Example", "role": "victim", "redact_as": "[victim]"}]
        with self.assertRaisesRegex(GuardrailError, "protected person"):
            darkweb.build_queries(self.c, 6)


class TestRun(Base):
    def test_text_leads_kept_as_t4_and_never_verified(self):
        res = self.run_dw()
        self.assertEqual(res["status"], "done")
        self.assertEqual(res["kept"], 1)
        robin = [l for l in self.c.leads.values() if l.found_by == "robin"]
        self.assertEqual(len(robin), 1)
        l = robin[0]
        self.assertEqual((l.source_tier, l.status), ("T4", "needs-public-confirm"))
        self.assertIn("never verified", l.notes)
        # even a matching verified fact elsewhere cannot verify it
        self.c.add_lead("claim", l.summary, [min(self.c.leads)], source_url="https://www.example-court.gov/x",
                        found_by="manual", confidence=0.9)
        from ingest import corroborate_all
        corroborate_all(self.c)
        self.c.recompute_statuses()
        self.assertEqual((l.source_tier, l.status), ("T4", "needs-public-confirm"))
        with self.assertRaises(GuardrailError):
            self.c.set_status(l.lead_id, "verified")

    def test_blocked_pages_logged_by_category_only(self):
        self.run_dw()
        log = (self.c.dir / "darkweb" / "query-log.jsonl").read_text()
        for cat in ("blocked: leak", "blocked: market", "blocked: dox", "blocked: file"):
            self.assertIn(cat, log)
        for bad in ("leaksbbbb", "shopcccc", "doxdddd", "fileseeee", "credentials", "Home address"):
            self.assertNotIn(bad, log)
            self.assertNotIn(bad, (self.c.dir / "darkweb" / "leads.jsonl").read_text())
        rows = [json.loads(x) for x in (self.c.dir / "darkweb" / "leads.jsonl").read_text().splitlines()]
        self.assertEqual([r["tier"] for r in rows], ["T4"])
        self.assertEqual(rows[0]["found_by"], "robin")

    def test_queries_only_the_subjects_names(self):
        self.run_dw()
        self.assertTrue(self.seen_queries)
        for q in self.seen_queries:
            self.assertTrue(q.startswith(('"Jordan Quill Example"', '"Jordan Example"')), q)

    def test_tripwire_aborts_and_purges(self):
        res = self.run_dw("results_tripwire.jsonl")
        self.assertEqual(res["status"], "aborted: prohibited category")
        self.assertFalse(self.run_dir.exists(), "the run's data is purged")
        self.assertFalse([l for l in self.c.leads.values() if l.found_by == "robin"])
        self.assertFalse((self.c.dir / "darkweb" / "leads.jsonl").exists())
        lines = (self.c.dir / "darkweb" / "query-log.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["status"], "aborted: prohibited category")
        self.assertNotIn("onion", lines[0])

    def test_leadchain_itself_still_refuses_onion(self):
        with self.assertRaises(GuardrailError):
            check_url("http://exampleforumaaaaaaaa.onion/thread/1")


class TestIsolationProof(unittest.TestCase):
    def setUp(self):
        self.good = json.loads((FX / "compose_good.json").read_text())

    def verdict(self, cfg) -> tuple[bool, list[str]]:
        res = prove_isolation.check(cfg)
        return all(ok for ok, _ in res), [w for ok, w in res if not ok]

    def test_good_config_passes(self):
        ok, bad = self.verdict(self.good)
        self.assertTrue(ok, bad)

    def mutate(self, fn) -> list[str]:
        cfg = copy.deepcopy(self.good)
        fn(cfg["services"]["robin-safe"])
        ok, bad = self.verdict(cfg)
        self.assertFalse(ok)
        return bad

    def test_each_rule_fails_when_broken(self):
        self.assertTrue(any("read-only" in b for b in self.mutate(lambda s: s.update(read_only=False))))
        self.assertTrue(any("cap_drop" in b for b in self.mutate(lambda s: s.update(cap_drop=[]))))
        self.assertTrue(any("one writable mount" in b for b in self.mutate(
            lambda s: s["volumes"].append({"type": "bind", "source": "/Users/x/data", "target": "/data"}))))
        self.assertTrue(any("tor-hidden-service" in b for b in self.mutate(
            lambda s: s["volumes"].append({"type": "bind", "source": "/Users/x/robin/tor-hidden-service",
                                           "target": "/var/lib/tor/hs", "read_only": True}))))
        self.assertTrue(any("cloud LLM key" in b for b in self.mutate(
            lambda s: s["environment"].update(OPENAI_API_KEY="x"))))
        self.assertTrue(any("8766" in b for b in self.mutate(
            lambda s: s["environment"].update(LLM_BASE_URL="http://host.docker.internal:8765/v1"))))
        self.assertTrue(any("host network" in b for b in self.mutate(lambda s: s.update(network_mode="host"))))
        self.assertTrue(any("docker socket" in b for b in self.mutate(
            lambda s: s["volumes"].append({"type": "bind", "source": "/var/run/docker.sock",
                                           "target": "/var/run/docker.sock", "read_only": True}))))

    def test_cli_exit_codes(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        bad = copy.deepcopy(self.good)
        bad["services"]["robin-safe"]["read_only"] = False
        (tmp / "bad.json").write_text(json.dumps(bad))
        self.assertEqual(prove_isolation.main(["--config-json", str(FX / "compose_good.json")]), 0)
        self.assertEqual(prove_isolation.main(["--config-json", str(tmp / "bad.json")]), 1)

    def test_shipped_files(self):
        env = (ROOT / "robin_safe" / "env.safe.example").read_text()
        self.assertIn("host.docker.internal:8766/v1", env)
        self.assertNotIn("8765", env.split("(the old example said 8765)")[-1])
        compose = (ROOT / "robin_safe" / "docker-compose.robin-safe.yml").read_text()
        self.assertIn("read_only: true", compose)
        self.assertIn("cap_drop: [ALL]", compose)
        self.assertNotRegex(compose.split("# never mount")[0], r"(?i)hidden")
        self.assertIn("do not delete", (ROOT / "robin_safe" / "FLAG-for-Clover.md").read_text().lower())


if __name__ == "__main__":
    unittest.main()
