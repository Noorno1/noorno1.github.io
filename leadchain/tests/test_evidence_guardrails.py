"""lc evidence, hard rules (evidence/guard.py), enforced in code:

non-subjects refused; face search, mugshot aggregators and remove-for-fee sites blocked; no dark web; no PACER
purchase; no download of copyrighted-third-party or unknown-status items; no secret in any output; no mail or HTTP
POST code path; request drafts are files headed "DRAFT: not sent" that ask for a fee quote first.
"""
from __future__ import annotations

import ast
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import config  # noqa: E402
import evidence_sim as sim  # noqa: E402
import leadchain  # noqa: E402
from evidence import core, guard  # noqa: E402
from evidence.model import Item  # noqa: E402
from guardrails import GuardrailError  # noqa: E402

TOKEN = "0123456789abcdef0123456789abcdef01234567"
KEY = "AIzaSyTESTKEYtestkeyTESTKEYtestkey12345"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = mock.patch.object(config, "CASES_DIR", self.tmp)
        self.p.start()
        self.e = mock.patch.dict(os.environ, {"LEADCHAIN_ENV_FILE": "/nonexistent/.env", "COURTLISTENER_TOKEN": "",
                                              "YOUTUBE_API_KEY": ""})
        self.e.start()

    def tearDown(self):
        self.e.stop()
        self.p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestSubjects(Base):
    def test_protected_roles_refused(self):
        for role in ("victim", "relative", "witness", "minor", "private"):
            c = sim.make_case(self.tmp, slug=f"x-{role}", name="Shanann Watts", role=role)
            with self.assertRaises(GuardrailError):
                guard.check_subject(c)
            with self.assertRaises(GuardrailError):
                core.discover(c, None, 5, None, sim.fetcher(c))

    def test_minor_refused(self):
        c = sim.make_case(self.tmp, slug="kid", name="Some Child", dob="2015-01-01", role="convicted")
        with self.assertRaises(GuardrailError):
            guard.check_subject(c)

    def test_unknown_role_without_record_refused(self):
        c = sim.make_case(self.tmp, slug="nobody", name="Pat Nobody", role="unknown")
        with self.assertRaises(GuardrailError):
            guard.check_subject(c)

    def test_convicted_subject_allowed(self):
        self.assertEqual(guard.check_subject(sim.make_case(self.tmp)), "convicted")

    def test_cli_refusal_exit_code_and_no_request(self):
        c = sim.make_case(self.tmp, slug="victim-case", name="Shanann Watts", role="victim")
        self.assertEqual(leadchain.main(["evidence", "discover", c.slug]), 3)
        self.assertFalse((c.dir / "evidence_items.csv").exists())


class TestBlockedSources(unittest.TestCase):
    def test_face_search_aggregators_onion_pacer(self):
        for url in ("https://pimeyes.com/en", "https://facecheck.id/", "https://www.mugshots.com/x",
                    "https://bustedmugshots.com/a", "https://unpublisharrest.com/", "http://abcdefghijklmnop.onion/",
                    "https://ecf.cod.uscourts.gov/cgi-bin/DktRpt.pl", "https://pacer.uscourts.gov/",
                    "https://images.google.com/searchbyimage?image_url=x", "https://tineye.com/search",
                    "https://www.vinelink.com/"):
            with self.subTest(url=url), self.assertRaises(GuardrailError):
                guard.check_evidence_url(url)

    def test_official_pages_allowed(self):
        for url in ("https://www.weldgov.com/news", "https://www.courtlistener.com/api/rest/v4/search/",
                    "https://appsdoc.wi.gov/lop/"):
            guard.check_evidence_url(url)

    def test_sources_option_rejects_face_search(self):
        with self.assertRaises(ValueError):
            core.discover(sim.make_case(Path(tempfile.mkdtemp())), ["pimeyes"], 5, None, None)


class TestDownloads(unittest.TestCase):
    def item(self, **k):
        d = dict(kind="filing", title="t", url="https://www.weldgov.com/a.pdf", source_name="x", source_type="agency",
                 public_record_status="court-filed", licence="public-domain", identity_status="matched")
        d.update(k)
        return Item(**d)

    def test_rules(self):
        self.assertTrue(guard.may_fetch(self.item())[0])
        for k in ({"public_record_status": "copyrighted-third-party"}, {"public_record_status": "unknown"},
                  {"licence": "unknown"}, {"licence": "all-rights-reserved"}, {"identity_status": "namesake?"},
                  {"identity_status": "not-subject"}, {"protected_people_present": "True"},
                  {"source_type": "youtube", "url": "https://www.youtube.com/watch?v=x"},
                  {"url": "https://www.mugshots.com/a.jpg"}):
            with self.subTest(k=k):
                self.assertFalse(guard.may_fetch(self.item(**k))[0])

    def test_fields_validated(self):
        with self.assertRaises(ValueError):
            self.item(licence="free")
        with self.assertRaises(ValueError):
            self.item(public_record_status="public")
        with self.assertRaises(ValueError):
            self.item(kind="faceprint")


class TestSecrets(Base):
    def test_no_secret_in_any_output(self):
        with mock.patch.dict(os.environ, {"COURTLISTENER_TOKEN": TOKEN, "YOUTUBE_API_KEY": KEY}):
            c = sim.make_case(self.tmp)
            rec = sim.Recorder()
            f = sim.fetcher(c, rec)
            core.discover(c, None, 40, None, f)
            core.fetch(c, [i.item_id for i in core.list_items(c)], f)
            core.request_draft(c, "Weld County District Attorney", ["E0001"])
            core.pack(c)
            import dossier
            dossier.write(c)
            self.assertTrue(any(h.get("Authorization") == f"Token {TOKEN}" for _, h in rec.calls))
            for p in c.dir.rglob("*"):
                if p.is_file():
                    data = p.read_bytes()
                    with self.subTest(file=str(p.relative_to(c.dir))):
                        self.assertNotIn(TOKEN.encode(), data)
                        self.assertNotIn(KEY.encode(), data)
                        if p.suffix != ".pdf":
                            self.assertIsNone(guard.SECRET_RE.search(data.decode("utf-8", "replace")))
            for url, _ in rec.calls:  # never in a URL either (URLs are logged)
                self.assertNotIn(TOKEN, url)
                self.assertNotIn(KEY, url)

    def test_scrub(self):
        with mock.patch.dict(os.environ, {"YOUTUBE_API_KEY": KEY}):
            self.assertEqual(guard.scrub_secrets(f"x {KEY} y"), "x [secret] y")
        self.assertEqual(guard.scrub_secrets("ghp_" + "a" * 36), "[secret]")


class TestNoSending(Base):
    def test_no_mail_or_post_code_path(self):
        bad = re.compile(r"smtplib|sendmail|email\.mime|requests\.post|httpx|method\s*=\s*['\"]POST|\.post\(|"
                         r"urlopen\([^)]*data=|aiohttp|imaplib|webbrowser")
        for p in sorted((ROOT / "evidence").glob("*.py")):
            src = p.read_text()
            self.assertIsNone(bad.search(src), f"{p.name} has a sending code path")
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    mods = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                    for m in mods:
                        self.assertFalse(m.split(".")[0] in ("smtplib", "requests", "httpx", "imaplib", "aiohttp"),
                                         f"{p.name} imports {m}")

    def test_fetcher_is_get_only(self):
        import inspect

        import net
        src = inspect.getsource(net.Fetcher._raw_get)
        self.assertNotIn("data=", src)

    def test_request_draft_is_a_file_only(self):
        c = sim.make_case(self.tmp)
        rec = sim.Recorder()
        f = sim.fetcher(c, rec)
        core.discover(c, ["statecourt"], 5, None, f)
        n = len(rec.calls)
        p1 = core.request_draft(c, "Weld County District Attorney", ["E0001", "E9999"], fee_cap=40)
        p2 = core.request_draft(c, "Weld County District Attorney", ["E0001"])
        self.assertEqual(len(rec.calls), n)  # no request of any kind
        self.assertNotEqual(p1, p2)  # never overwritten
        txt = p1.read_text()
        self.assertTrue(txt.startswith("DRAFT: not sent"))
        for part in ("To: Records custodian, Weld County District Attorney", "Subject: Public records request",
                     "Legal basis: the Colorado Criminal Justice Records Act (C.R.S. 24-72-301",
                     "please quote any fee before work starts", "$40", "E0001", "Unknown item ids ignored: E9999"):
            self.assertIn(part, txt)
        self.assertEqual(p1.parent, c.dir / "drafts")
        fed = core.request_draft(c, "Federal Bureau of Investigation", [])
        self.assertIn("5 U.S.C. 552", fed.read_text())

    def test_draft_redacts_protected_names(self):
        c = sim.make_case(self.tmp)
        c.add_person("Shanann Watts", "victim", redact_as="[victim]")
        c.save()
        p = core.request_draft(c, "Weld County District Attorney (re: Shanann Watts)", [])
        self.assertNotIn("Shanann", p.read_text())
        self.assertNotIn("shanann", p.name.lower())


class TestBlockedList(unittest.TestCase):
    def test_face_search_in_both_lists(self):
        import guardrails
        for d in ("pimeyes.com", "facecheck.id"):
            self.assertIn(d, guard.EVIDENCE_BLOCKED)
            self.assertTrue(any(d == b or d.endswith(b) for b in guardrails.BLOCKED_DOMAINS), d)


if __name__ == "__main__":
    unittest.main()
