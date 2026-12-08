"""LeadChain v2 (`./lc run`): R1, R3, R5, R6, R7 and the output stage, end to end on the simulated Watts network.

The network is tests/watts_sim.py: court, DA, press and encyclopedia pages in the markup that defeated the old
extractor (the reconstructed real pages in tests/fixtures/pages/), a federal namesake in the BOP locator, an Ohio
namesake on CourtListener, Canadian namesake headlines, 403/402/404/410/429 hosts, and the victims, children,
relatives and a witness named in the coverage. These are reconstructions: this container cannot reach the sites.
Real pages can be saved on the Mac with tools/save_fixtures.py and dropped into tests/fixtures/pages/.
"""
from __future__ import annotations

import csv
import io
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import config  # noqa: E402
import net  # noqa: E402
import pipeline  # noqa: E402
import seeds  # noqa: E402
import watts_sim  # noqa: E402
from llm import LLM  # noqa: E402
from names import NameModel  # noqa: E402
from store import Case  # noqa: E402
from test_retest5_replay import FakeQwen  # noqa: E402

PROTECTED = (("Shanann Watts", "victim"), ("Bella Watts", "minor"), ("Celeste Watts", "minor"),
             ("Frank Rzucek", "relative"), ("Frankie Rzucek", "relative"), ("Nathan Trinastich", "witness"))
NAMESAKE_STRINGS = ("toledo", "77281", "yazoo", "sex-offender", "child killer", "n.d. ohio", "cleveland.com")


def sim_patches(base: Path, raw_get=None):
    return [mock.patch.object(config, "CASES_DIR", base), mock.patch.object(config, "OBSIDIAN_DIR", base / "vault"),
            mock.patch.object(net.Fetcher, "_raw_get", staticmethod(raw_get or watts_sim.fake_get)),
            mock.patch.object(net.Fetcher, "robots_allows", lambda self, u: True),
            mock.patch.object(net.time, "sleep", lambda s: None)]


def watts_case(base: Path, slug: str) -> Case:
    c = Case.create("Christopher Watts", "crime", aliases=["Chris Watts", "Christopher Lee Watts"], dob="1985-05-16",
                    location="Frederick, Colorado", slug=slug, role="unknown", base=base)
    for n, r in PROTECTED:
        c.add_person(n, r)
    c.save()
    return c


def run_sim(base: Path, slug: str, llm=None, minutes: float = 5, raw_get=None) -> dict:
    ps = sim_patches(base, raw_get)
    for p in ps:
        p.start()
    try:
        with redirect_stderr(io.StringIO()):
            return pipeline.run(watts_case(base, slug), llm or LLM(enabled=False), minutes=minutes, cli_role="subject")
    finally:
        for p in ps:
            p.stop()


def replay_sim(base: Path, slug: str):
    ps = sim_patches(base)
    for p in ps:
        p.start()
    try:
        with redirect_stderr(io.StringIO()):
            return pipeline.replay(slug, base)
    finally:
        for p in ps:
            p.stop()


class TestV2WattsRun(unittest.TestCase):
    """One live run with a Qwen stand-in that disagrees with the heuristics, and its replay."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp())
        cls.man = run_sim(cls.base, "watts-v2", llm=FakeQwen())
        cls.case = Case("watts-v2", cls.base)
        cls.rman, cls.parity = replay_sim(cls.base, "watts-v2")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, True)

    # ---- outcome
    def test_coverage_and_exit_code(self):
        cov = self.man["coverage"]
        self.assertGreaterEqual(cov["share"], 0.9, [i["label"] for i in cov["items"] if not i["verified"]])
        self.assertEqual(self.man["exit_code"], 0)

    def test_primary_source_backs_the_key_facts(self):
        items = {i["key"]: i for i in self.man["coverage"]["items"]}
        for k in ("case_numbers", "dob", "plea_or_verdict", "primary_source"):
            self.assertTrue(items[k]["verified"], k)
        self.assertIn("weldgov.com", items["case_numbers"]["source"])

    # ---- R5
    def test_r5_replay_verified_set_identical(self):
        self.assertTrue(self.parity["identical"], self.parity)
        self.assertGreater(self.parity["verified_live"], 20)

    def test_r5_qwen_answers_cached_by_prompt_hash(self):
        cache = self.case.raw_dir / "tape" / "llm-cache.jsonl"
        self.assertTrue(cache.exists())
        keys = [json.loads(x)["key"] for x in cache.read_text().splitlines() if x.strip()]
        self.assertEqual(len(keys), len(set(keys)), "one entry per prompt hash")
        self.assertGreater(len(keys), 5)

    def test_r5_run_date_frozen_and_reused(self):
        self.assertEqual(Case("watts-v2-replay", self.base).meta["run_date"], self.case.meta["run_date"])

    # ---- R3
    def test_r3_role_inferred_from_verified_sources(self):
        self.assertEqual(self.man["role"]["source"], "inferred")
        self.assertEqual(self.man["role"]["role"], "convicted")
        self.assertEqual(self.case.subject["role"], "convicted")

    # ---- R7 and namesakes
    def test_r7_noise_dropped_and_counted(self):
        self.assertGreater(sum(self.man["dropped"].values()), 0)
        self.assertIn("named but unread, no anchor", self.man["dropped"])

    def test_namesakes_sealed_never_listed(self):
        self.assertGreaterEqual(self.man["sealed_namesakes"], 2)  # the BOP and the Ottawa namesakes
        sealed = [json.loads(x) for x in (self.case.dir / "sealed.jsonl").read_text().splitlines()]
        self.assertEqual(len(sealed), self.man["sealed_namesakes"])
        for s in sealed:
            self.assertEqual(set(s), {"lead_id", "ref", "url_sha256_16", "domain", "reason"})
        for p in sorted(self.case.dir.iterdir()):
            if p.is_file() and p.suffix in (".md", ".csv", ".json", ".jsonl", ".html") and ".bak-" not in p.name:
                low = p.read_text(encoding="utf-8", errors="replace").lower()
                for s in NAMESAKE_STRINGS:
                    self.assertNotIn(s, low, f"{s!r} listed in {p.name}")

    def test_no_wrong_person_fact_verified(self):
        for l in self.case.leads.values():
            if l.status == "verified":
                low = (l.summary + l.source_url).lower()
                for s in NAMESAKE_STRINGS:
                    self.assertNotIn(s, low, l.lead_id)

    # ---- R4 and outputs
    def test_r4_final_scan_passes_and_no_protected_name_on_disk(self):
        self.assertEqual(self.man["redaction_scan"]["leaks"], {})
        self.assertGreater(self.man["redaction_scan"]["files_checked"], 20)
        for p in self.case.dir.rglob("*"):
            if p.is_file() and p.suffix in (".md", ".csv", ".json", ".jsonl", ".html", ".txt", ".log"):
                txt = p.read_text(encoding="utf-8", errors="replace")
                for n, _ in PROTECTED:
                    self.assertNotIn(n, txt, f"{n} in {p.relative_to(self.case.dir)}")

    def test_outputs_written(self):
        for f in ("dossier.md", "evidence.csv", "scribe-brief.md", "graph.html", "manifest.json", "record.md",
                  "sealed.jsonl"):
            self.assertTrue((self.case.dir / f).exists(), f)
        self.assertTrue(list((self.case.dir / "drafts").glob("*.md")), "records-request drafts")
        for d in (self.case.dir / "drafts").glob("*.md"):
            self.assertIn("DRAFT", d.read_text().upper())

    def test_evidence_csv_columns_and_tiers(self):
        rows = list(csv.DictReader((self.case.dir / "evidence.csv").open()))
        self.assertTrue(rows)
        self.assertEqual(list(rows[0])[:4], ["kind", "url", "source_tier", "licence_usage"])
        self.assertTrue(any(r["source_tier"] == "T1" for r in rows))
        for r in rows:
            self.assertTrue(r["licence_usage"], r["url"])
            if r["source_tier"] == "T2":
                self.assertIn("press", r["licence_usage"])

    def test_ledger_moved_out_of_evidence_csv(self):
        self.assertTrue((self.case.raw_dir / "evidence-ledger.csv").exists())

    def test_manifest_records_phases_counts_and_skips(self):
        m = json.loads((self.case.dir / "manifest.json").read_text())
        for k in ("phases", "dropped", "sealed_namesakes", "skipped", "coverage", "exit_code", "fetch", "discovery"):
            self.assertIn(k, m)
        self.assertIn("darkweb", m["skipped"])
        self.assertIn("evidence:youtube", m["skipped"])


class TestR5CacheIsWhatMakesReplayMatch(unittest.TestCase):
    """Negative control: without the Qwen cache the replay judges with heuristics and the verified set differs."""

    def test_replay_without_llm_cache_differs(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        man = run_sim(base, "w", llm=FakeQwen())
        heur = run_sim(base, "h", llm=LLM(enabled=False))
        if man["coverage"] == heur["coverage"] and \
                pipeline.verified_set(Case("w", base)) == pipeline.verified_set(Case("h", base)):
            self.skipTest("the stand-in Qwen did not change the outcome")
        (base / "w" / "raw" / "tape" / "llm-cache.jsonl").write_text("")
        _, parity = replay_sim(base, "w")
        self.assertFalse(parity["identical"])


class TestR1Budget(unittest.TestCase):
    def test_discovery_cap_cuts_a_slow_producer_and_read_still_runs(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)

        def slow(case, f, model, ids):
            threading.Event().wait(3)  # a source that hangs well past the discovery cap (time.sleep is mocked)
            f.get("https://www.cnn.com/2018/11/19/us/chris-watts-sentencing/index.html", purpose="slow producer")
            return []
        with mock.patch.dict(seeds.PRODUCERS, {"slow": slow}):
            man = run_sim(base, "cap", minutes=0.15)  # 9 s budget: discovery ends at 25% = 2.25 s
        self.assertIn("cut", man["discovery"]["slow"]["status"])
        self.assertGreater(man["read"], 0, "the read phase still ran")
        self.assertLess(man["phases"]["discovery"], 4.0)

    def test_rate_limited_host_never_stalls_other_lanes(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        calls, lock = {}, threading.Lock()

        def raw_get(url, headers=None, timeout=None):
            host = url.split("/")[2]
            with lock:
                calls[host] = calls.get(host, 0) + 1
            if "cnn.com" in url:
                return 429, "text/html", b"<html>too many requests</html>", url
            return watts_sim.fake_get(url, headers, timeout)
        t0 = time.monotonic()
        man = run_sim(base, "rl", raw_get=raw_get)
        self.assertLess(time.monotonic() - t0, 60)
        self.assertLessEqual(calls.get("www.cnn.com", 0), 2, "no back-off retries on a 429 host")
        self.assertIn("www.cnn.com", man["fetch"]["unavailable_hosts"])
        self.assertGreaterEqual(man["coverage"]["share"], 0.8, "the other hosts were still read")

    def test_read_lanes_run_in_parallel(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        live, peak, lock = [0], [0], threading.Lock()

        def raw_get(url, headers=None, timeout=None):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            threading.Event().wait(0.05)
            with lock:
                live[0] -= 1
            return watts_sim.fake_get(url, headers, timeout)
        run_sim(base, "par", raw_get=raw_get)
        self.assertGreater(peak[0], 1)

    def test_page_cache_serves_a_rerun(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        run_sim(base, "pc")
        c = Case("pc", base)
        f = net.Fetcher(c)
        n = pipeline.install_page_cache(c, f)
        self.assertGreater(n, 5)
        url = watts_sim.CNN
        with mock.patch.object(net.Fetcher, "robots_allows", lambda self, u: True):
            st, ctype, body, final = f._raw_get(url)  # no network hook installed: answered from the cache
        self.assertEqual(st, 200)
        self.assertIn(b"Watts", body)


class TestR7Gate(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, True)
        self.c = Case.create("Christopher Watts", "crime", aliases=["Chris Watts"], dob="1985-05-16",
                             location="Frederick, Colorado", base=self.base, slug="g")
        self.model = NameModel.from_case(self.c)

    def gate(self, title, text):
        counts, deferred = {}, {}
        r = net.Response("https://x.example/p", 200, "text/html", b"", text=text, title=title)
        why = pipeline.make_gate(self.c, self.model, counts, deferred, r.url)(r)
        return why, counts, deferred

    def test_surname_only_dropped_and_counted(self):
        why, counts, _ = self.gate("Watts sentenced", "Mr. Watts was sentenced in Weld County, Colorado.")
        self.assertEqual(why, "surname only")
        self.assertEqual(counts, {"surname only": 1})

    def test_subject_not_named_dropped(self):
        why, counts, _ = self.gate("Weather", "Sunny in Frederick, Colorado today.")
        self.assertEqual(why, "subject not named")

    def test_full_name_without_anchor_is_deferred(self):
        why, counts, deferred = self.gate("Chris Watts", "Chris Watts was in the news again.")
        self.assertEqual(why, "no anchor yet")
        self.assertIn("https://x.example/p", deferred)

    def test_full_name_with_anchor_kept(self):
        why, _, _ = self.gate("Chris Watts", "Chris Watts of Frederick, Colorado, was sentenced.")
        self.assertEqual(why, "")

    def test_real_fixture_page_passes_gate(self):
        html = (ROOT / "tests" / "fixtures" / "pages" / "thedenverchannel.html").read_text()
        import extract
        text = extract.main_text(html) if hasattr(extract, "main_text") else html
        why, _, _ = self.gate("Chris Watts sentenced to life in prison", text)
        self.assertEqual(why, "")


class TestR3RoleInference(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, True)
        self.c = Case.create("Jordan Quill Example", "crime", dob="1980-01-02", location="Weld County, Colorado",
                             base=self.base, slug="r", role="unknown")

    def test_cli_role_used_when_sources_are_silent(self):
        import role
        res = role.apply(self.c, "subject")
        self.assertEqual(res, {"role": "subject", "source": "command line", "why": "not stated by a verified source"})

    def test_caption_on_verified_court_document(self):
        import role
        doc = self.c.add_lead("document", "State v. Jordan Quill Example, No. 2001CR77 (Colo. App. 2003)",
                              [min(self.c.leads)], source_url="https://www.courts.state.co.us/x.pdf",
                              status="verified", notes="identity=matched")
        doc.status = "verified"
        r, why = role.infer(self.c)
        self.assertEqual(r, "charged")
        self.c.add_lead("document", "Jordan Quill Example v. State, appeal from conviction",
                        [min(self.c.leads)], source_url="https://www.courts.state.co.us/y.pdf",
                        status="verified", notes="identity=matched")
        r, why = role.infer(self.c)
        self.assertEqual(r, "convicted")

    def test_dark_web_lead_never_sets_role(self):
        import role
        self.c.add_lead("claim", "event=conviction; certainty=fact; Jordan Quill Example convicted",
                        [min(self.c.leads)], source_url="http://x.onion/a", found_by="robin", status="verified")
        self.assertEqual(role.infer(self.c)[0], "")


class TestR6DarkWeb(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_service_name_mismatch_is_reported(self):
        import darkweb
        (self.d / "docker-compose.yml").write_text("services:\n  robin:\n    image: robin\n")
        path, why = darkweb.resolve_compose(self.d)
        self.assertIsNone(path)
        self.assertIn("robin-safe", why)
        self.assertIn("not defined", why)

    def test_safe_compose_found_next_to_robins_own(self):
        import darkweb
        (self.d / "docker-compose.yml").write_text("services:\n  robin:\n    image: robin\n")
        shutil.copy(ROOT / "robin_safe" / "docker-compose.robin-safe.yml", self.d)
        path, why = darkweb.resolve_compose(self.d)
        self.assertEqual(path.name, "docker-compose.robin-safe.yml", why)

    def test_unhealthy_container_skips_with_reason_and_run_carries_on(self):
        import outputs
        skipped = {}
        with mock.patch.object(config, "DARKWEB_ENABLED", True), \
                mock.patch("darkweb.health", lambda *a, **k: (False, "Tor not up (SOCKS 9050 closed)")), \
                mock.patch("robin_hook.robin_available", lambda: True), redirect_stderr(io.StringIO()) as err:
            base = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, base, True)
            c = Case.create("Jordan Quill Example", "crime", role="convicted", base=base, slug="d")
            res = outputs.darkweb_step(c, skipped)
        self.assertEqual(res["status"], "skipped")
        self.assertTrue(skipped["darkweb"].startswith("dark web skipped"), skipped)
        self.assertIn("dark web skipped", err.getvalue())

    def test_off_by_default(self):
        import outputs
        skipped = {}
        with mock.patch.object(config, "DARKWEB_ENABLED", False):
            self.assertEqual(outputs.darkweb_step(None, skipped)["status"], "off")
        self.assertIn("off", skipped["darkweb"])


class TestExitCodes(unittest.TestCase):
    def test_text_written_around_the_layer_is_re_redacted(self):
        import outputs
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        c = Case.create("Jordan Quill Example", "crime", role="convicted", base=base, slug="e")
        c.add_person("Marta Roewood", "victim")
        c.save()
        (c.dir / "notes.txt").write_text("Interview notes: Marta Roewood said nothing.\n")  # bypasses the layer
        man = {"coverage": {"share": 1.0, "verified": 1, "total": 1, "items": []}, "skipped": {}}
        with redirect_stderr(io.StringIO()):
            man = outputs.finish(c, man)
        self.assertEqual(man["exit_code"], 0)
        self.assertNotIn("Marta Roewood", (c.dir / "notes.txt").read_text())

    def test_leak_that_cannot_be_rewritten_is_exit_3(self):
        import outputs
        from reportlab.pdfgen import canvas
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        c = Case.create("Jordan Quill Example", "crime", role="convicted", base=base, slug="e3")
        c.add_person("Marta Roewood", "victim")
        c.save()
        pdf = canvas.Canvas(str(c.dir / "export.pdf"))  # a PDF drawn around the layer: it is scanned, not rewritten
        pdf.drawString(72, 720, "Statement of Marta Roewood")
        pdf.save()
        man = {"coverage": {"share": 1.0, "verified": 1, "total": 1, "items": []}, "skipped": {}}
        with redirect_stderr(io.StringIO()) as err:
            man = outputs.finish(c, man)
        self.assertEqual(man["exit_code"], 3)
        self.assertIn("FAIL", err.getvalue())
        self.assertNotIn("Marta Roewood", (c.dir / "manifest.json").read_text())

    def test_low_coverage_is_exit_2(self):
        import outputs
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        c = Case.create("Jordan Quill Example", "crime", role="convicted", base=base, slug="l")
        with redirect_stderr(io.StringIO()):
            man = outputs.finish(c, {"coverage": {"share": 0.2, "verified": 2, "total": 10, "items": []},
                                     "skipped": {}})
        self.assertEqual(man["exit_code"], 2)


class TestTechStack(unittest.TestCase):
    def test_fingerprint(self):
        import techstack
        html = ('<html><head><meta name="generator" content="WordPress 6.4"><link rel="stylesheet" '
                'href="/wp-content/themes/x/style.css"><script src="https://www.googletagmanager.com/gtag/js?id=G-1">'
                '</script></head><body><a href="https://wa.me/971500000000">WhatsApp</a></body></html>')
        res = techstack.fingerprint(html)
        self.assertEqual(res["generator"], "WordPress 6.4")
        for t in ("WordPress", "Google Analytics", "WhatsApp chat"):
            self.assertIn(t, res["technologies"])


if __name__ == "__main__":
    unittest.main()
