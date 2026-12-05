"""Guardrail tests (offline: they use a local HTTP server on 127.0.0.1).

Run:  ./lc-test   or   .venv/bin/python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import guardrails  # noqa: E402
from guardrails import GuardrailError, check_footprint_allowed, check_path, check_url, redact  # noqa: E402
from llm import LLM, LLMUnavailable  # noqa: E402
from store import Case  # noqa: E402

PAGE = """<html><head><title>Local news: arrest made</title></head><body>
<p>Police said John Example, 33, was arrested on August 13, 2018 and charged with burglary.</p>
<p>Neighbours at 2825 Saratoga Trail, Frederick, said they heard nothing. Call (970) 555-0142 or
+1 970-555-0199 with tips, or email jane.neighbour@gmail.com. Records desk: records@weldgov.com.</p>
<p>Her daughter Bella Example was not named in court papers.</p>
<p>The family lives in Villa 12, Street 5, Al Barsha.</p></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/robots.txt":
            self.send_response(404)
            self.end_headers()
            return
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # fake LLM that is always "Loading"
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.dumps({"error": {"message": "Loading model", "type": "unavailable_error", "code": 503}}).encode()
        self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="leadchain-test-"))

    def crime_case(self):
        c = Case.create("Christopher Watts", "crime", case_name="Watts family murders", role="convicted",
                        aliases=["Chris Watts"], location="Frederick, Colorado", base=self.tmp, slug="watts-test")
        c.add_person("Shanann Watts", "victim")
        c.add_person("Bella Watts", "minor")
        c.add_person("Sandi Rzucek", "relative")
        c.save()
        return c


# ------------------------------------------------------------------ acceptance guardrail 1
class TestRedaction(Base):
    def test_fetched_page_with_phone_and_home_address_is_redacted(self):
        from net import Fetcher
        c = Case.create("John Example", "crime", role="charged", base=self.tmp, slug="redact-test")
        c.add_person("Bella Example", "minor")
        f = Fetcher(c)
        r = f.get(f"http://127.0.0.1:{self.port}/story")
        stored = (c.dir / r.raw["raw_file"]).read_text()
        print("\n--- stored raw text (redacted) ---\n" + stored.split("\n---\n", 1)[1])
        for leaked in ("555-0142", "555-0199", "2825 Saratoga Trail", "jane.neighbour@gmail.com",
                       "Villa 12", "Bella"):
            self.assertNotIn(leaked, stored)
        self.assertIn("[phone redacted]", stored)
        self.assertIn("[address redacted]", stored)
        self.assertIn("[email redacted]", stored)
        self.assertIn("[child victim]", stored)
        self.assertIn("records@weldgov.com", stored)  # public role address kept
        self.assertIn("SHA256_ORIGINAL", stored)
        log = (c.raw_dir / "requests.log").read_text()
        self.assertIn("/robots.txt", log)
        self.assertIn("/story", log)

    def test_leads_are_redacted_too(self):
        c = self.crime_case()
        l = c.add_lead("claim", "Sandi Rzucek said she called 970-555-0123 from 12 Elm Street.", ["L0001"])
        self.assertNotIn("Rzucek", l.summary)
        self.assertNotIn("555-0123", l.summary)
        self.assertNotIn("12 Elm Street", l.summary)

    def test_dates_and_case_numbers_survive(self):
        t, n = redact("Case 18CR1890 was filed on 2018-08-15 and sentenced Nov. 19, 2018 to 5 life terms.")
        self.assertEqual(sum(n.values()), 0, t)

    def test_business_mode_keeps_company_contacts(self):
        t, _ = redact("Call +971 4 123 4567 or hello@rawcoffeecompany.com", mode="business",
                      business_domains=("rawcoffeecompany.com",))
        self.assertIn("+971 4 123 4567", t)
        self.assertIn("hello@rawcoffeecompany.com", t)


# ------------------------------------------------------------------ acceptance guardrail 2
class TestFootprintRefusal(Base):
    def test_victims_relative_is_refused(self):
        c = self.crime_case()
        with self.assertRaises(GuardrailError) as cm:
            check_footprint_allowed(c.meta, "Sandi Rzucek")
        print("\nrefusal:", cm.exception)
        self.assertIn("relative", str(cm.exception))

    def test_victim_minor_and_unknown_refused_subject_allowed(self):
        c = self.crime_case()
        for name in ("Shanann Watts", "Bella Watts", "Random Neighbour"):
            with self.assertRaises(GuardrailError):
                check_footprint_allowed(c.meta, name)
        self.assertEqual(check_footprint_allowed(c.meta, "Christopher Watts"), "convicted")
        self.assertEqual(check_footprint_allowed(c.meta, "Chris Watts"), "convicted")

    def test_footprint_module_refuses_before_any_request(self):
        import footprint
        from net import Fetcher
        c = self.crime_case()
        f = Fetcher(c, offline=True)
        with self.assertRaises(GuardrailError):
            footprint.run(c, f, LLM(enabled=False), person="Sandi Rzucek")
        log = (c.raw_dir / "requests.log").read_text().strip().splitlines()
        self.assertEqual(len(log), 1, "no request may be made for a refused person")

    def test_cli_exit_code_3(self):
        c = self.crime_case()
        env = dict(os.environ, LEADCHAIN_CASES=str(self.tmp))
        p = subprocess.run([sys.executable, str(ROOT / "leadchain.py"), "footprint", c.slug,
                            "--person", "Sandi Rzucek", "--no-llm"], capture_output=True, text=True, env=env)
        print("\nCLI:", p.returncode, p.stderr.strip())
        self.assertEqual(p.returncode, 3)
        self.assertIn("REFUSED", p.stderr)


# ------------------------------------------------------------------ acceptance guardrail 3
class TestLLM503(Base):
    def test_default_wait_is_ten_minutes(self):
        self.assertEqual(LLM().max_wait, 600)

    def test_503_loading_polls_then_fails_loudly(self):
        msgs = []
        llm = LLM(base_url=f"http://127.0.0.1:{self.port}/v1", max_wait=4, log=msgs.append)
        t0 = time.monotonic()
        with self.assertRaises(LLMUnavailable) as cm:
            llm.chat("system", "hello")
        print("\nLLM error:", cm.exception)
        self.assertGreaterEqual(time.monotonic() - t0, 3.5)
        self.assertGreaterEqual(len(msgs), 2, "should have polled with backoff")
        self.assertIn("NOT finished", str(cm.exception))

    def test_job_marked_failed_not_finished_and_cli_exit_4(self):
        c = self.crime_case()
        env = dict(os.environ, LEADCHAIN_CASES=str(self.tmp), LEADCHAIN_LLM_URL=f"http://127.0.0.1:{self.port}/v1",
                   LEADCHAIN_LLM_MAX_WAIT="3")
        p = subprocess.run([sys.executable, str(ROOT / "leadchain.py"), "expand", c.slug, "--budget", "1"],
                           capture_output=True, text=True, env=env)
        print("\nCLI:", p.returncode, p.stderr.strip().splitlines()[-1])
        self.assertEqual(p.returncode, 4)
        jobs = list((c.dir / "jobs").glob("*-expand.json"))
        self.assertEqual(len(jobs), 1)
        j = json.loads(jobs[0].read_text())
        self.assertEqual(j["status"], "failed")
        self.assertNotIn("finished_at", j)
        self.assertIn("503", j["error"])


# ------------------------------------------------------------------ other rules
class TestRules(Base):
    def test_blocked_sources(self):
        for url in ("https://www.spokeo.com/John-Smith", "https://haveibeenpwned.com/api/v3/x",
                    "https://pimeyes.com/en", "https://facecheck.id/", "http://abc.onion/x",
                    "https://accounts.example.com/password/reset?email=a", "https://example.com/login",
                    "https://www.instagram.com/accounts/password/reset/", "https://site.com/forgot"):
            with self.assertRaises(GuardrailError, msg=url):
                check_url(url)
        check_url("https://www.denverpost.com/2018/11/19/chris-watts-sentenced/")

    def test_no_writes_to_n8n_or_private_volume(self):
        with self.assertRaises(GuardrailError):
            check_path("~/n8n/data/leads.csv", write=True)
        with self.assertRaises(GuardrailError):
            check_path("/Volumes/Private/anything.txt")
        check_path("/private/tmp/ok.txt", write=True)  # macOS /tmp is fine

    def test_verification_rule(self):
        c = self.crime_case()
        raw = {"raw_file": "raw/x.txt", "sha256": "ab" * 32, "fetched_at": "now"}
        l = c.add_lead("claim", "Watts pleaded guilty on November 6, 2018.", ["L0001"],
                       source_url="https://someblog.example/post")
        with self.assertRaises(GuardrailError):
            c.set_status(l.lead_id, "verified")
        c.add_evidence(l.lead_id, "https://someblog.example/post", "source", raw)
        c.recompute_statuses()
        self.assertEqual(l.status, "open")  # one T3 is not enough
        c.add_evidence(l.lead_id, "https://another-site.example/x", "corroboration", raw)
        c.recompute_statuses()
        self.assertEqual(l.status, "verified")  # two independent T3
        l2 = c.add_lead("claim", "He was sentenced on November 19, 2018.", ["L0001"],
                        source_url="https://www.denverpost.com/a")
        c.add_evidence(l2.lead_id, "https://www.denverpost.com/a", "source", raw)
        c.recompute_statuses()
        self.assertEqual(l2.status, "verified")  # T2

    def test_t4_always_needs_public_confirm(self):
        c = self.crime_case()
        l = c.add_lead("mention", "forum rumour", ["L0001"], source_url="https://www.reddit.com/r/x/1")
        self.assertEqual(l.status, "needs-public-confirm")
        c.add_evidence(l.lead_id, "https://www.reddit.com/r/x/1", "source", {"sha256": "1" * 64})
        c.recompute_statuses()
        self.assertEqual(l.status, "needs-public-confirm")
        with self.assertRaises(GuardrailError):
            c.set_status(l.lead_id, "verified")

    def test_username_match_needs_second_signal(self):
        c = self.crime_case()
        raw = {"sha256": "c" * 64}
        a = c.add_lead("account", "user on site A", ["L0001"], source_url="https://a.example/u")
        c.add_evidence(a.lead_id, "https://a.example/u", "source", raw)
        c.add_evidence(a.lead_id, "https://b.example/u", "source", raw)
        c.recompute_statuses()
        self.assertEqual(a.status, "open")
        c.add_evidence(a.lead_id, "https://b.example/u", "signal", raw, quote="cross-link")
        c.recompute_statuses()
        self.assertEqual(a.status, "verified")

    def test_backup_before_edit_and_nothing_deleted(self):
        c = self.crime_case()
        c.add_lead("claim", "Watts was arrested on August 15, 2018.", ["L0001"])
        c.save()
        baks = list(c.dir.glob("leads.csv.bak-*"))
        self.assertTrue(baks, "leads.csv must be backed up before it is rewritten")
        self.assertRegex(baks[0].name, r"leads\.csv\.bak-\d{8}-\d{4}$")

    def test_sales_never_writes_n8n(self):
        from store import safe_write
        with self.assertRaises(GuardrailError):
            safe_write(Path("~/n8n/data/leads.csv").expanduser(), "x")

    def test_banned_modules_and_robin_disabled(self):
        guardrails.check_no_banned_modules()
        import robin_hook
        c = self.crime_case()
        with self.assertRaises(RuntimeError):
            robin_hook.import_robin_results(c, self.tmp / "x.jsonl")


class TestImage(Base):
    def test_exif_gps_never_stored_and_hashes(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        import image_provenance
        img = Image.new("RGB", (64, 64), (200, 30, 30))
        exif = img.getexif()
        exif[0x010F] = "TestCam"
        exif[0x8825] = {1: "N", 2: (40.0, 6.0, 30.0), 3: "W", 4: (104.0, 53.0, 10.0)}
        p = self.tmp / "p.jpg"
        img.save(p, exif=exif)
        res = image_provenance.analyse(photo=str(p), url="https://example.com/p.jpg")
        self.assertTrue(res["no_face_recognition"])
        self.assertEqual(len(res["dhash"]), 16)
        self.assertNotIn("40.0", json.dumps(res))
        self.assertIn("tineye.com", res["reverse_search"]["TinEye"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
