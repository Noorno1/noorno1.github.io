"""Tests for seed-pack, the Hermes queue job, and the Obsidian vault/hub configuration. Offline."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import hermes  # noqa: E402
import obsidian  # noqa: E402
import seed_pack  # noqa: E402
from store import Case  # noqa: E402

PACK_MD = """# Watts family murders — sources

- [Chris Watts sentenced to life](https://www.denverpost.com/2018/11/19/chris-watts-sentenced/)
- Arrest affidavit: https://www.weldgov.com/files/watts-affidavit.pdf
- People search (should be refused): https://www.spokeo.com/Christopher-Watts
"""
PACK_CSV = "title,url,notes\nDA press release,https://www.weldda.com/news/watts,plea deal\n,not a url,\n"


class TestSeedPack(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pack = self.tmp / "watts-family-murders"
        (self.pack / "notes").mkdir(parents=True)
        (self.pack / "sources.md").write_text(PACK_MD)
        (self.pack / "notes" / "extra.csv").write_text(PACK_CSV)
        (self.pack / ".hidden.md").write_text("https://ignored.example/")
        self.cases = self.tmp / "cases"
        self.c = Case.create("Christopher Watts", "crime", role="convicted", dob="1985-05-16",
                             location="Frederick, Colorado", base=self.cases, slug="watts-family-murders")

    def test_parse_and_import(self):
        res = seed_pack.run(self.c, self.pack)
        self.assertEqual(res["found"], 4)
        self.assertEqual(res["added"], 3)
        self.assertEqual(len(res["refused"]), 1)
        self.assertIn("spokeo", res["refused"][0])
        urls = {l.source_url: l for l in self.c.leads.values() if l.found_by == "seed-pack"}
        self.assertEqual(urls["https://www.denverpost.com/2018/11/19/chris-watts-sentenced/"].summary,
                         "Chris Watts sentenced to life")
        self.assertIn("plea deal", urls["https://www.weldda.com/news/watts"].notes)
        self.assertEqual(urls["https://www.weldgov.com/files/watts-affidavit.pdf"].type, "document")  # county government: T1
        self.assertEqual(seed_pack.run(self.c, self.pack)["duplicates"], 3)

    def test_cli_uses_pack_folder_name_as_case(self):
        env = dict(os.environ, LEADCHAIN_CASES=str(self.cases))
        p = subprocess.run([sys.executable, str(ROOT / "leadchain.py"), "seed-pack", str(self.pack)],
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('"added": 3', p.stdout)
        self.assertIn("./lc expand watts-family-murders", p.stderr)


class TestHermesJob(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.c = Case.create("Christopher Watts", "crime", role="convicted", base=self.tmp, slug="watts")

    def test_job_has_caps_and_wait(self):
        path = hermes.write_job(self.c, depth=2, budget=50, out_dir=str(self.tmp / "queue"))
        job = hermes.parse(path.read_text())
        self.assertEqual(path.parent, self.tmp / "queue")
        self.assertEqual(job["CMD"], "./lc expand watts --depth 2 --budget 50 --max-handles 3 --handle-seconds 90")
        self.assertIn("wait_for_qwen.py", job["PRE"])
        self.assertEqual(job["RETRY_ON_EXIT"], "4")
        self.assertGreater(int(job["TIMEOUT_S"]), 50 * 45)
        nollm = hermes.parse(hermes.render(self.c, no_llm=True))
        self.assertTrue(nollm["CMD"].endswith("--no-llm"))
        self.assertEqual(nollm["PRE"], "")

    def test_runner_refuses_foreign_commands(self):
        bad = self.tmp / "bad.job"
        bad.write_text(f"WORKDIR={ROOT}\nCMD=rm -rf /tmp/x\n")
        p = subprocess.run(["bash", str(ROOT / "tools" / "run_job.sh"), str(bad)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 3)
        bad.write_text(f"WORKDIR={ROOT}\nCMD=./lc list; rm -rf /tmp/x\n")
        p = subprocess.run(["bash", str(ROOT / "tools" / "run_job.sh"), str(bad)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 3)


class TestObsidian(unittest.TestCase):
    def test_vault_and_hub(self):
        tmp = Path(tempfile.mkdtemp())
        vault = tmp / "vault"
        c = Case.create("Christopher Watts", "crime", case_name="Watts family murders", role="convicted",
                        base=tmp, slug="watts")
        note = obsidian.write(c, vault=vault, hub="Tabish")
        self.assertIn("[[Tabish]]", note.read_text())
        hub = vault / "Tabish.md"
        self.assertIn(f"[[{obsidian.note_name(c)}]]", hub.read_text())
        hub.write_text("# Tabish\n\nmy own notes\n")  # the user's existing hub note
        obsidian.write(c, vault=vault, hub="Tabish")
        text = hub.read_text()
        self.assertTrue(text.startswith("# Tabish\n\nmy own notes\n"))
        self.assertEqual(text.count(obsidian.note_name(c)), 1)
        self.assertTrue(list(vault.glob("Tabish.md.bak-*")), "hub note backed up before it is changed")
        obsidian.write(c, vault=vault, hub="Tabish")
        self.assertEqual(hub.read_text().count(obsidian.note_name(c)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
