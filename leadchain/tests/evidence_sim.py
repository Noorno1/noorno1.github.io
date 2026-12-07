"""A simulated network for `lc evidence` (no internet in the test container).

SHAPE-MODELLED FIXTURES, NOT REAL RESPONSES. Each answer copies the structure of the real API (Wayback CDX JSON,
CourtListener v4 search, YouTube Data API v3 search/videos, Internet Archive advancedsearch/metadata, MuckRock
api_v1/foia) so the adapters' parsing, identity check, licence rules and guardrails can be tested. The titles and
addresses are illustrative: they are never written into a real case. Real responses are saved on the Mac with
tools/save_fixtures.py --evidence (see README).

Traps: another Christopher Watts in a federal court in Ohio (CourtListener) and in Ohio city records (Internet
Archive); a non-official YouTube channel; copyrighted TV video; an agency page that names the victims; a public-domain
court order with a free download; a court site that is gone (archived copy only).
"""
from __future__ import annotations

import json
from pathlib import Path

PDF = b"%PDF-1.4\n% simulated court document for tests\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
CO_FOLDER = "www.courts.state.co.us/userfiles/file/Court_Probation/19th_Judicial_District/caseofinterest/2018CR2003/"
WELD_PAGE = "https://www.weldgov.com/departments/district_attorney/news/2018/people_v_watts_discovery_release"
WELD_PDF = "https://www.weldgov.com/files/sharedassets/public/da/2018cr2003-discovery-part-1.pdf"
BWC = "https://www.weldgov.com/files/sharedassets/public/da/2018cr2003-frederick-pd-body-camera-2018-08-13.mp4"
INTERVIEW = "https://www.weldgov.com/files/sharedassets/public/da/2018cr2003-cbi-interview-recording.mp4"
IA_PD = "people-v-watts-2018cr2003-sentencing-order"


def cdx(rows):
    return json.dumps([["timestamp", "original", "mimetype", "statuscode"]] + rows).encode()


def html(title, body, links=()):
    a = "".join(f'<li><a href="{u}">{t}</a></li>' for u, t in links)
    return (f"<html><head><title>{title}</title></head><body><article><h1>{title}</h1><p>{body}</p>"
            f"<p>{'Released under the Colorado Criminal Justice Records Act. ' * 8}</p><ul>{a}</ul></article>"
            f"</body></html>").encode()


COURT_CDX = cdx([[f"2018112{i}000000", f"http://{CO_FOLDER.replace('.us/', '.us:80/')}{n}", "application/pdf", "200"]
                 for i, n in enumerate(["COMPLAINT%20AND%20INFORMATION.pdf", "Arrest%20Warrant%20Affidavit.pdf",
                                        "Sentencing%20Order.pdf"])])
WELD_CDX = cdx([["20181122000000", WELD_PAGE, "text/html", "200"],
                ["20181122000000", WELD_PDF, "application/pdf", "200"]])
WELD_HTML = html("People v. Christopher Lee Watts (18CR2003): discovery released",
                 "November 21, 2018. The Weld County District Attorney's Office released discovery in People v. "
                 "Christopher Lee Watts, case 18CR2003, Weld County District Court, after the court allowed it. "
                 "The victims were Shanann Watts and her daughters Bella and Celeste. Christopher Watts, 33, of "
                 "Frederick, was sentenced on November 19, 2018.",
                 [(WELD_PDF, "Discovery, part 1 (PDF)"), (BWC, "Frederick Police body camera, August 13, 2018"),
                  (INTERVIEW, "CBI interview recording")])
CL = json.dumps({"count": 1, "results": [{
    "caseName": "United States v. Christopher Watts", "court": "Northern District of Ohio", "court_id": "ohnd",
    "docketNumber": "1:19-cr-00412", "docket_absolute_url": "/docket/1234567/united-states-v-watts/",
    "dateFiled": "2019-07-01", "recap_documents": [{"description": "Indictment", "is_available": False,
                                                    "absolute_url": "/docket/1234567/1/united-states-v-watts/"}]}]}).encode()
YT_SEARCH = json.dumps({"items": [
    {"id": {"videoId": "simDA000001"}, "snippet": {
        "title": "Weld County DA news conference after Christopher Watts sentencing",
        "description": "Weld County District Attorney speaks after Christopher Watts was sentenced in case 18CR2003 at "
                       "Weld County District Court in Greeley, Colorado.",
        "channelId": "", "channelTitle": "Weld County Government", "publishedAt": "2018-11-19T20:00:00Z"}},
    {"id": {"videoId": "simLC000001"}, "snippet": {
        "title": "Chris Watts body cam footage: Frederick police at the home",
        "description": "Body camera footage released by the Weld County District Attorney in the case against "
                       "Christopher Watts (18CR2003), Frederick, Colorado.",
        "channelId": "", "channelTitle": "Law&Crime Network", "publishedAt": "2018-11-21T18:00:00Z"}},
    {"id": {"videoId": "simRR000001"}, "snippet": {
        "title": "Chris Watts reaction video", "description": "my thoughts",
        "channelId": "", "channelTitle": "Random Reacts", "publishedAt": "2020-01-01T00:00:00Z"}}]}).encode()
YT_VIDEOS = json.dumps({"items": [
    {"id": "simDA000001", "contentDetails": {"duration": "PT14M2S"}, "status": {"license": "youtube"}, "snippet": {}},
    {"id": "simLC000001", "contentDetails": {"duration": "PT1H2M3S"}, "status": {"license": "youtube"},
     "snippet": {}}]}).encode()
IA_SEARCH = json.dumps({"response": {"docs": [
    {"identifier": "kdvr-christopher-watts-sentencing-2018", "title": "Christopher Watts sentencing (KDVR broadcast)",
     "description": "Broadcast coverage of the sentencing at Weld County District Court, case 18CR2003.",
     "mediatype": "movies", "collection": ["tvnews"], "date": "2018-11-19T00:00:00Z"},
    {"identifier": IA_PD, "title": "People v. Christopher Lee Watts, 2018CR2003: sentencing order",
     "description": "Order of the District Court, Weld County, Colorado, case 2018CR2003.", "mediatype": "texts",
     "licenseurl": "http://creativecommons.org/publicdomain/mark/1.0/", "collection": ["courtdocuments"],
     "date": "2018-11-19T00:00:00Z"},
    {"identifier": "akron-council-minutes-1999", "title": "Akron, Ohio city council minutes 1999: Christopher Watts",
     "description": "Christopher Watts, 52, of Akron, Ohio, spoke on zoning.", "mediatype": "texts",
     "licenseurl": "http://creativecommons.org/publicdomain/mark/1.0/", "date": "1999-03-01"}]}}).encode()
IA_META = json.dumps({"files": [{"name": "sentencing-order.pdf", "source": "original", "size": str(len(PDF))},
                                {"name": "sentencing-order_djvu.txt", "source": "derivative", "size": "100"}]}).encode()
MUCK = json.dumps({"results": [{
    "absolute_url": "/foi/frederick-1234/chris-watts-body-camera-footage-55555/",
    "title": "Chris Watts body camera footage", "agency_name": "Frederick Police Department",
    "datetime_done": "2019-01-10T00:00:00", "description": "Body worn camera footage of the August 2018 welfare "
    "check at the Watts home in Frederick, Colorado, case 18CR2003.",
    "communications": [{"files": [{"ffile": "https://cdn.muckrock.com/foia_files/2019/01/10/released_records_index.pdf",
                                   "title": "Released records index", "datetime": "2019-01-10T00:00:00"}]}]}]}).encode()

# (substring, status, body): first match wins
ROUTES = [
    ("cdx/search/cdx?url=www.courts.state.co.us", 200, COURT_CDX),
    ("cdx/search/cdx?url=weldgov.com", 200, WELD_CDX),
    ("cdx/search/cdx", 200, b"[]"),
    ("id_/http://www.courts.state.co.us", 200, PDF),
    ("www.courts.state.co.us/", 404, b""),  # the old court site is gone
    (WELD_PAGE, 200, WELD_HTML),
    (WELD_PDF, 200, PDF),
    ("courtlistener.com/api/rest/v4/search", 200, CL),
    ("googleapis.com/youtube/v3/search", 200, YT_SEARCH),
    ("googleapis.com/youtube/v3/videos", 200, YT_VIDEOS),
    ("archive.org/advancedsearch.php", 200, IA_SEARCH),
    (f"archive.org/metadata/{IA_PD}", 200, IA_META),
    (f"archive.org/download/{IA_PD}/", 200, PDF),
    ("muckrock.com/api_v1/foia", 200, MUCK),
]


class Recorder:
    """fake _raw_get: answers from ROUTES and remembers every request (url, headers)."""

    def __init__(self, routes=None):
        self.routes = routes or ROUTES
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers=None, timeout=None):
        self.calls.append((url, dict(headers or {})))
        for k, st, body in self.routes:
            if k in url:
                ctype = ("application/json" if body[:1] in (b"{", b"[") else
                         "application/pdf" if body.startswith(b"%PDF") else "text/html")
                return st, ctype, body, url
        return 404, "text/html", b"", url


def make_case(base: Path, slug: str = "christopher-watts-record", **subject):
    """The Watts record case with the facts an identity-matched lookup learns (case number, court, custody)."""
    from unittest import mock

    import config
    from store import Case
    with mock.patch.object(config, "CASES_DIR", base):
        c = Case.create(subject.pop("name", "Christopher Watts"), subject.pop("profile", "crime"),
                        case_name="Christopher Watts: record lookup",
                        aliases=subject.pop("aliases", ["Chris Watts", "Christopher Lee Watts"]),
                        dob=subject.pop("dob", "1985-05-16"), location=subject.pop("location", "Frederick, Colorado"),
                        slug=slug)
    c.subject.update({"role": "convicted", "case_numbers": ["18CR2003"], "court": "Weld County District Court",
                      "custody_state": "WI", "facility": "Dodge Correctional Institution", **subject})
    c.save()
    return c


def fetcher(case, rec: Recorder | None = None):
    from net import Fetcher
    f = Fetcher(case)
    f._raw_get = rec or Recorder()
    f.robots_allows = lambda u: True
    f.sleep = lambda s: None
    return f
