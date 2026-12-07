"""Retest 5, Part B (G1-G5) and retest 6 U4: evidence noise, kinds, cache redaction, press re-hosts, targets.

Retest 5: 121 of 123 evidence items were noise (surname-only matches, podcasts as body-cam, a DOC search form as a
booking photo titled with a facility the page never showed), and raw caches held protected names."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import config  # noqa: E402
import evidence_sim as sim  # noqa: E402
from evidence import core  # noqa: E402
from evidence.base import Adapter, kind_rules, listing_check, redact_cache  # noqa: E402
from evidence.model import Item  # noqa: E402
from evidence.press import Press  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.p = mock.patch.object(config, "CASES_DIR", self.base)
        self.p.start()
        self.addCleanup(self.p.stop)
        self.c = sim.make_case(self.base)
        self.f = sim.fetcher(self.c)


class TestG3Noise(Base):
    def item(self, title, desc="", **kw):
        return Item(kw.pop("kind", "press"), title, kw.pop("url", "https://example.org/x"), "src",
                    kw.pop("source_type", "youtube"), context=desc, **kw)

    def test_surname_alone_is_noise(self):
        ok, why = listing_check(self.c, self.item("Watts family reunion 2018 in Weld County"))
        self.assertFalse(ok)
        self.assertIn("not named in full", why)

    def test_full_name_without_anchor_is_noise(self):
        self.assertFalse(listing_check(self.c, self.item("Christopher Watts plays guitar", "a cover song"))[0])

    def test_full_name_and_anchor_is_listed(self):
        ok, why = listing_check(self.c, self.item("Christopher Watts hearing", "Weld County District Court"))
        self.assertTrue(ok, why)

    def test_noise_is_counted_not_listed(self):
        a = Adapter(self.c, self.f)
        a.add(self.item("Watts lookalike", "nothing"))
        self.assertEqual((len(a.result.items), a.result.noise), (0, 1))

    def test_podcast_is_never_bodycam(self):
        it = kind_rules(self.item("Chris Watts bodycam breakdown | true crime podcast episode 12", kind="bodycam",
                                  file_type="video"))
        self.assertEqual(it.kind, "press")

    def test_bodycam_needs_official_source_and_media(self):
        self.assertEqual(kind_rules(self.item("body cam", kind="bodycam", source_type="archive",
                                              file_type="video")).kind, "press")
        self.assertEqual(kind_rules(self.item("body cam", kind="bodycam", source_type="agency",
                                              file_type="html")).kind, "press")
        self.assertEqual(kind_rules(self.item("body cam", kind="bodycam", source_type="agency",
                                              file_type="video")).kind, "bodycam")

    def test_doc_search_form_is_portal(self):
        it = kind_rules(self.item("Wisconsin Department of Corrections — offender locator", kind="mugshot",
                                  source_type="mugshot"))
        self.assertEqual(it.kind, "portal")


class TestG4CacheRedaction(Base):
    def test_cache_written_redacted(self):
        raw = json.dumps({"items": [{"title": "Christopher Watts case", "description":
                                     "The victims were Shanann Watts and her daughters Bella and Celeste."}]})
        out = redact_cache(self.c, raw)
        for n in ("Shanann", "Bella", "Celeste"):
            self.assertNotIn(n, out)
        self.assertIn("Watts", out)  # the subject is never redacted

    def test_adapter_cache_on_disk_is_redacted(self):
        import os
        with mock.patch.dict(os.environ, {"YOUTUBE_API_KEY": "test-placeholder-key"}):
            core.discover(self.c, ["youtube", "agency"], 12, None, self.f)
        for p in (self.c.dir / "evidence" / "cache").rglob("*.json"):
            txt = p.read_text()
            for n in ("Shanann", "Bella", "Celeste"):
                self.assertNotIn(n, txt, p)


class TestG1PressRehost(Base):
    def test_rehost_is_link_only_child_of_the_release(self):
        import hashlib
        raw = self.c.dir / "raw" / "denver7.txt"
        raw.parent.mkdir(exist_ok=True)
        body = ("URL: https://www.denver7.com/news/watts-discovery\n---\nThe Weld County District Attorney released "
                "the discovery documents in the case against Christopher Watts: 2,000 pages, video and audio.")
        raw.write_text(body)
        lead = self.c.add_lead("document", "Watts discovery documents released", [min(self.c.leads)],
                               source_url="https://www.denver7.com/news/watts-discovery", found_by="record:ddg",
                               notes="identity=matched (full name, case number)")
        self.c.add_evidence(lead.lead_id, lead.source_url, "source",
                            {"raw_file": "raw/denver7.txt", "sha256": hashlib.sha256(body.encode()).hexdigest()})
        self.c.save()
        core.discover(self.c, ["agency", "press"], 12, None, self.f)
        items = core.list_items(self.c)
        press = [i for i in items if i.source_type == "press"]
        self.assertEqual(len(press), 1)
        p = press[0]
        self.assertEqual((p.kind, p.public_record_status, p.licence), ("press", "copyrighted-third-party",
                                                                       "all-rights-reserved"))
        parent = next(i for i in items if i.item_id == p.parent_id)
        self.assertEqual(parent.source_type, "agency")
        self.assertFalse(core.fetch(self.c, [p.item_id], self.f)[0][1], "a press copy is never downloaded")


class TestG2YouTubeNoKey(Base):
    def test_evidence_md_says_youtube_skipped(self):
        import os
        env = {k: v for k, v in os.environ.items() if k != "YOUTUBE_API_KEY"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(config, "secret", lambda n: None):
            core.discover(self.c, ["youtube"], 4, None, self.f)
        md = (self.c.dir / "EVIDENCE.md").read_text()
        self.assertIn("YouTube skipped: no key", md)
        self.assertIn("leadchain/.env", md)

    def test_channel_list_has_no_invented_ids(self):
        import csv
        rows = list(csv.DictReader((ROOT / "evidence" / "official_channels.csv").open()))
        for r in rows:
            if r["channel_id"]:
                self.assertRegex(r["channel_id"], r"^UC[\w-]{22}$")
                self.assertIn("not confirmed", r["notes"], "an id not checked on YouTube says so")


class TestG5Targets(Base):
    def test_offline_sim_meets_targets(self):
        import io
        from contextlib import redirect_stdout
        import check_watts_evidence as cwe
        out = io.StringIO()
        with redirect_stdout(out):
            code = cwe.offline(self.base / "off", saved=False)
        txt = out.getvalue()
        self.assertEqual(code, 0, txt)
        for label in ("at least 4 source types", "at least 5 primary items", "no noise item listed",
                      "no protected name anywhere in the case folder"):
            self.assertIn(f"PASS  {label}", txt)


if __name__ == "__main__":
    unittest.main()
