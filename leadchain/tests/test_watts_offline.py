"""End-to-end Watts record lookup against a simulated network (no internet): DuckDuckGo answers with
its 202 challenge, CourtListener and BOP return namesakes, Wikipedia and its cited sources carry
the real case. The acceptance checker must PASS: case material verified, namesakes set aside."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import config  # noqa: E402
import crimerecord  # noqa: E402
import identity  # noqa: E402
import report  # noqa: E402
from llm import LLM  # noqa: E402
from net import Fetcher  # noqa: E402
from store import Case  # noqa: E402

PAD = "<p>" + "Background paragraph about the investigation and the court process. " * 8 + "</p>"
DP = "https://www.denverpost.com/2018/11/19/chris-watts-sentenced/"
WELD = "https://www.weldgov.com/files/watts-plea-agreement.pdf"


def page(title, body):
    return f"<html><head><title>{title}</title></head><body><article><p>{body}</p>{PAD}</article></body></html>".encode()


WIKI = page("Watts family murders - Wikipedia",
            "Christopher Lee Watts (born May 16, 1985) murdered his pregnant wife and two daughters at their home in "
            "Frederick, Colorado, in August 2018. Watts pleaded guilty on November 6, 2018, and was sentenced on "
            "November 19, 2018 in Weld County District Court."
            f'</p><p><a href="{DP}">Denver Post</a> <a href="{WELD}">Plea agreement</a>'
            '<a href="https://www.wikidata.org/wiki/Special:EntityPage/Q56">Wikidata item</a>')
DENVERPOST = page("Chris Watts sentenced to life - The Denver Post",
                  "Chris Watts, 33, of Frederick, was sentenced on Nov. 19, 2018 to five consecutive life sentences "
                  "without the possibility of parole in Weld County District Court.")
PLEA = page("People v. Christopher Lee Watts — plea agreement",
            "District Court, Weld County, Colorado. The People of the State of Colorado v. Christopher Lee Watts, "
            "date of birth 05/16/1985. Christopher Watts pleaded guilty to first-degree murder on November 6, 2018.")
OHIO_NEWS = page("Man arrested - Cleveland",
                 "Christopher Watts was arrested on drug charges on March 2, 2019 by Cleveland police, Ohio.")
COURTLISTENER = json.dumps({"results": [{"caseName": "United States v. Christopher Watts", "court": "District Court, N.D. Ohio",
                                         "dateFiled": "2009-03-02", "absolute_url": "/opinion/111/united-states-v-watts/",
                                         "snippet": "wire fraud"}]}).encode()
NOW = identity.age_on(date(1985, 5, 16), date.today())
BOP = json.dumps({"InmateLocator": [{"nameFirst": "CHRISTOPHER", "nameLast": "WATTS", "age": str(NOW + 14),
                                     "inmateNum": "11111-111", "faclName": "FCI Elkton"}]}).encode()
GDELT = json.dumps({"articles": [{"url": "https://www.cleveland.com/2019/03/02/watts-arrest.html",
                                  "title": "Christopher Watts arrested", "seendate": "20190302T000000Z"}]}).encode()
ROUTES = {
    "html.duckduckgo.com": (202, b"<div class='anomaly-modal'>bots use DuckDuckGo too</div>"),
    "courtlistener.com/api": (200, COURTLISTENER), "bop.gov/PublicInfo": (200, BOP),
    "api.gdeltproject.org": (200, GDELT), "cleveland.com": (200, OHIO_NEWS),
    "en.wikipedia.org/wiki/Watts_family_murders": (200, WIKI), "en.wikipedia.org/wiki/Chris_Watts": (200, WIKI),
    "denverpost.com/2018": (200, DENVERPOST), "weldgov.com/files": (200, PLEA),
}


def fake_get(url, headers=None, timeout=None):
    for k, (st, body) in ROUTES.items():
        if k in url:
            ctype = "application/json" if body[:1] in (b"{", b"[") else "text/html"
            return st, ctype, body, url
    return 404, "text/html", b"", url


class TestWattsOffline(unittest.TestCase):
    def test_lookup_verifies_case_material_and_sets_aside_namesakes(self):
        tmp = Path(tempfile.mkdtemp())
        with mock.patch.object(config, "CASES_DIR", tmp):
            c = Case.create("Christopher Watts", "crime", case_name="Christopher Watts: record lookup",
                            aliases=["Chris Watts", "Christopher Lee Watts"], dob="1985-05-16",
                            location="Frederick, Colorado", slug="christopher-watts-record")
            c.autosave = True
            f = Fetcher(c)
            f._raw_get = fake_get
            f.robots_allows = lambda u: True
            f.sleep = lambda s: None
            stats = crimerecord.run(c, f, LLM(enabled=False), budget=30)
            c.save()
            report.write(c)
            self.assertIn("html.duckduckgo.com", c.meta.get("unavailable_sources", {}))
            import check_watts
            out = io.StringIO()
            with redirect_stdout(out):
                # structural checks only: this small fixture does not carry the answer-key facts
                # (tests/test_watts_answer_key.py runs the full answer-key check on a complete simulation)
                code = check_watts.main("christopher-watts-record", key_path=None)
            self.assertEqual(code, 0, out.getvalue())
            self.assertGreaterEqual(stats["wikipedia"], 1)
            # retest 4, A2: a same-named record placed in another state (N.D. Ohio) with no anchor is rejected
            names = [l for l in c.leads.values() if l.status == "not-subject"]
            self.assertTrue(any("courtlistener.com" in l.source_url and "different state (Ohio)" in l.notes
                                for l in names), [(l.summary, l.notes) for l in names])
            self.assertFalse([l for l in c.leads.values() if l.found_by == "record:bop" and l.status == "verified"])
            sheet = (c.dir / "record.md").read_text()
            self.assertIn("Convicted", sheet.split("**Status:**")[1][:80])


if __name__ == "__main__":
    unittest.main(verbosity=2)
