"""A simulated network for an offline Watts rerun (no internet). Every trap from the Watts review is here:
the BOP namesake 77281-510 (L0014), "wanted to" (L0078...), a TV appeal "plea" (L0102), a pre-plea "conviction"
(L0100), "could face a life sentence" (L0109), a plea with a future sentence (L0126), a related-stories list
(L0071), a 403 page that a browser-like retry opens (L0057), a 402 page with an archive.org copy (L0035), a 406
page with no copy (L0040), 404 and 410 pages, and the children, relatives and a witness named in the coverage.
The answer-key facts are spread over court, news and encyclopedia pages as they are in reality. People other than
the subject carry the names used in public coverage; they must all be redacted in every output."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import identity

PAD = "<p>" + "The case drew national attention and coverage continued for months afterwards in print and on air. " * 6 + "</p>"
NOW = identity.age_on(date(1985, 5, 16), date.today())

CNN = "https://www.cnn.com/2018/11/19/us/chris-watts-sentencing/index.html"
NYT = "https://www.nytimes.com/2018/11/19/us/chris-watts-sentenced.html"
AP = "https://apnews.com/article/7d3b1d1c2e5f4a3b9c0e1f2a3b4c5d6e"
GREELEY = "https://www.greeleytribune.com/2018/11/06/chris-watts-pleads-guilty/"
COLORADOAN = "https://www.coloradoan.com/story/news/2018/11/19/chris-watts-sentencing-hearing/2052471002/"
CBS = "https://www.cbsnews.com/news/chris-watts-tv-interview-frederick-colorado/"
CBS_ARCHIVE = "https://web.archive.org/web/20180822000000/https://www.cbsnews.com/news/chris-watts-tv-interview-frederick-colorado/"
KDVR = "https://kdvr.com/news/local/chris-watts-case-timeline/"
NATPOST = "https://nationalpost.com/news/world/chris-watts-murders"
HEAVY = "https://heavy.com/news/2018/08/chris-watts/"
PEOPLE = "https://people.com/crime/chris-watts-murders/"
WELD = "https://www.weldgov.com/files/sharedassets/public/da/2018cr2003-watts-plea.pdf"
DP_CUSTODY = "https://www.denverpost.com/2018/12/05/chris-watts-moved-wisconsin-prison/"
# retest 3: pages whose real markup made the old extractor return nothing (reconstructed in tests/fixtures/pages)
NZH = "https://www.nzherald.co.nz/world/chris-watts-the-inside-story/ABC123/"
DENVER7 = "https://www.thedenverchannel.com/news/local-news/chris-watts-sentenced-to-life-in-prison"
NEWS24 = "https://www.news24.com/news24/world/news/watch-chris-watts-emotional-plea-20180816"
PAGES = Path(__file__).resolve().parent / "fixtures" / "pages"


MENU = "<ul>" + "".join(f'<li><a href="/section/{i}">Section {i}</a></li>' for i in range(12)) + "</ul>"


def page(title, body, extra=""):
    """A news page in the markup that defeated the old extractor: a site wrapper whose class contains 'nav', a
    paywall/subscribe wrapper, a share bar left unclosed, then the article (as on CBS / NZ Herald)."""
    return (f"<html><head><title>{title}</title><script>window.__S = {{\"html\": \"<div class='x'>\"}};</script></head>"
            f"<body class='nav-collapsed'><div id='site-wrap' class='site-nav-wrap'><nav>{MENU}</nav>"
            f"<div class='article-paywall subscribe-gate'><div class='social-share'><div class='share-tools'>"
            f"<button>Share</button><article><p>{body}</p>{PAD}</article>{extra}</div></div>"
            f"<footer>{MENU}</footer></body></html>").encode()


def wiki_page(title, body, extra=""):
    return (f"<html><head><title>{title}</title></head><body><div id='content'><p>{body}</p>{PAD}{extra}</div>"
            f"</body></html>").encode()


WIKI = wiki_page("Watts family murders - Wikipedia",
            "Christopher Lee Watts (born May 16, 1985) murdered his pregnant wife, Shanann, and their daughters, "
            "Bella, 4, and Celeste, 3, at their home in Frederick, Colorado, in August 2018. "
            "Watts and Shanann met in 2010 via Facebook and married on November 3, 2012. "
            "He was arrested on August 15, 2018, and Anadarko Petroleum fired him the same day. "
            "On November 6, 2018, Watts pleaded guilty to nine counts in Weld County District Court, case number "
            "18CR2003, before District Judge Marcelo Kopcow. "
            "On November 19, 2018, Watts was sentenced to five life sentences without the possibility of parole, "
            "three consecutive and two concurrent, plus 48 years for the unlawful termination of a pregnancy and 12 "
            "years for each of three counts of tampering with a deceased human body. "
            "On December 5, 2018, he was moved to Dodge Correctional Institution in Waupun, Wisconsin. "
            "Shanann's father, Frank Rzucek, and her brother Frankie Rzucek spoke at the sentencing. "
            "Neighbor Nathan Trinastich gave police footage from his security camera."
            "</p><p>" + " ".join(f'<a href="{u}">ref</a>' for u in (WELD, CNN, NYT, AP, GREELEY, COLORADOAN, CBS, KDVR,
                                                                  NATPOST, HEAVY, PEOPLE, DP_CUSTODY, NZH,
                                                                  DENVER7, NEWS24)) +
            '<a href="https://www.wikidata.org/wiki/Special:EntityPage/Q56">Wikidata item</a>')
WELD_DOC = page("People v. Christopher Lee Watts, 2018CR2003 — plea agreement",
                "District Court, Weld County, Colorado. Case Number 2018CR2003. The People of the State of Colorado "
                "v. Christopher Lee Watts, date of birth 05/16/1985. Christopher Watts was arrested on August 15, "
                "2018 by the Frederick Police Department. Christopher Watts pleaded guilty on November 6, 2018 to "
                "nine counts, including three counts of first-degree murder.")
RELATED = ('<div class="related-stories"><h3>Related stories</h3><ul>'
           '<li><a href="/a">Chris Watts wanted by the FBI after fleeing Colorado in 2019</a></li>'
           '<li><a href="/b">Chris Watts released on parole in a stunning 2021 decision</a></li></ul></div>'
           '<p>Read more: Chris Watts convicted of a new murder in 2022</p>')
CNN_P = page("Chris Watts sentenced to life in prison - CNN",
             "Chris Watts, 33, of Frederick, Colorado, was sentenced on November 19, 2018 to five life sentences "
             "without the possibility of parole in Weld County District Court. "
             "Weld County District Judge Marcelo Kopcow imposed the sentence on Watts on November 19, 2018. "
             "Watts pleaded guilty on November 6, 2018 to avoid the death penalty.", RELATED)
NYT_P = page("Chris Watts Sentenced to Life for Killing Pregnant Wife and Daughters - The New York Times",
             "Christopher Watts, 33, who pleaded guilty on November 6, 2018 to killing his family, was sentenced "
             "on November 19, 2018 in Weld County to life in prison without parole. "
             "He also received 48 years for the unlawful termination of a pregnancy and 12 years for each of three "
             "counts of tampering with a deceased human body, a total sentence of five life terms plus 84 years. "
             "He wanted to start a new life, prosecutors said. "
             "Anadarko Petroleum fired Watts on August 15, 2018, the day he was arrested.")
AP_P = page("Colorado man gets life in prison for killing pregnant wife, daughters - AP News",
            "Nov. 19, 2018. GREELEY, Colo. (AP) — Chris Watts, 33, was sentenced on Nov. 19, 2018 in Weld County "
            "to five life sentences without parole. "
            "The victims, Watts and her two daughters, were found on an oil site; her husband, Watts, led police there. "
            "Christopher Watts was born May 16, 1985, in Spring Lake, North Carolina, and later moved to Frederick.")
GREELEY_P = page("Chris Watts pleads guilty - Greeley Tribune",
                 "Chris Watts, 33, of Frederick pleaded guilty on November 6, 2018 and is expected to be sentenced "
                 "to life without parole on Nov. 19. Watts could face a life sentence on each count, prosecutors said.")
COLORADOAN_P = page("Chris Watts sentencing hearing - Coloradoan",
                    "Chris Watts, 33, of Frederick, was sentenced on November 19, 2018 in Weld County District Court "
                    "to five life sentences without the possibility of parole.")
CBS_P = page("Chris Watts TV interview - CBS News",
             "August 21, 2018 / CBS News. Chris Watts, 33, of Frederick, Colorado, made a tearful plea for the safe "
             "return of his family in a TV interview on Aug. 14, 2018. "
             "Standing on his porch, Chris Watts pleaded with reporters for any information about his family. "
             "If convicted, Chris Watts could face life in prison or the death penalty. "
             "Chris Watts has already been convicted in the eyes of many people in Frederick, residents said.")
DP_CUSTODY_P = page("Chris Watts moved to Wisconsin prison - The Denver Post",
                    "Chris Watts, 33, of Frederick, was moved on December 5, 2018 to Dodge Correctional Institution "
                    "in Waupun, Wisconsin, the Colorado Department of Corrections said.")
OHIO = page("Man arrested - Cleveland", "Christopher Watts, 29, of Toledo, Ohio, was arrested on drug charges on "
                                        "March 2, 2019 by Cleveland police.")
COURTLISTENER = json.dumps({"results": [{"caseName": "United States v. Christopher Watts",
                                         "court": "District Court, N.D. Ohio", "dateFiled": "2009-03-02",
                                         "absolute_url": "/opinion/111/united-states-v-watts/",
                                         "snippet": "wire fraud"}]}).encode()
BOP = json.dumps({"InmateLocator": [{"nameFirst": "CHRISTOPHER", "nameLast": "WATTS", "age": str(NOW + 1),
                                     "inmateNum": "77281-510", "faclName": "Yazoo City Low II",
                                     "actRelDate": "10/15/2025"}]}).encode()
GDELT = json.dumps({"articles": [
    {"url": "https://www.cleveland.com/2019/03/02/watts-arrest.html", "title": "Christopher Watts arrested",
     "seendate": "20190302T000000Z"},
    # retest 4, A2: other men named Christopher Watts in Ontario (T3, not fetched): labelled from the title
    {"url": "https://www.thepeterboroughexaminer.com/news/2023/05/10/child-killer-arrested.html",
     "title": "Child killer Christopher Watts arrested unlawfully at large", "seendate": "20230510T000000Z"},
    {"url": "https://www.stcatharinesstandard.ca/news/2023/05/10/child-killer-arrested.html",
     "title": "Child killer Christopher Watts arrested unlawfully at large", "seendate": "20230510T000000Z"},
    # retest 5, F4 (L0139): the title names no place and the page refuses automated fetches (403)
    {"url": "https://ottawasun.com/news/local-news/sex-offender-christopher-watts",
     "title": "Police warn public about high-risk sex offender Christopher Watts", "seendate": "20210301T000000Z"},
]}).encode()
WAYBACK_CBS = json.dumps({"archived_snapshots": {"closest": {"available": True, "url": CBS_ARCHIVE,
                                                             "timestamp": "20180822000000", "status": "200"}}}).encode()
NO_SNAPSHOT = json.dumps({"archived_snapshots": {}}).encode()

# url fragment -> (status for the LeadChain user agent, status for a browser-like retry, body)
ROUTES = [
    ("html.duckduckgo.com", 202, 202, b"<div class='anomaly-modal'>bots use DuckDuckGo too</div>"),
    ("courtlistener.com/api", 200, 200, COURTLISTENER), ("bop.gov/PublicInfo", 200, 200, BOP),
    ("api.gdeltproject.org", 200, 200, GDELT), ("cleveland.com", 200, 200, OHIO),
    ("archive.org/wayback/available?url=https%3A%2F%2Fwww.cbsnews.com", 200, 200, WAYBACK_CBS),
    ("archive.org/wayback/available", 200, 200, NO_SNAPSHOT),
    ("web.archive.org/web/20180822000000/", 200, 200, CBS_P),
    ("en.wikipedia.org/wiki/Watts_family_murders", 200, 200, WIKI), ("en.wikipedia.org/wiki/Chris_Watts", 200, 200, WIKI),
    ("weldgov.com/files", 200, 200, WELD_DOC), ("cnn.com/2018", 200, 200, CNN_P), ("nytimes.com/2018", 200, 200, NYT_P),
    ("apnews.com/article", 200, 200, AP_P), ("greeleytribune.com/2018", 200, 200, GREELEY_P),
    ("coloradoan.com/story", 403, 200, COLORADOAN_P),         # L0057: refuses the tool, opens for a browser UA
    ("cbsnews.com/news", 402, 402, b"<html>subscribe</html>"),  # L0035: paywalled; archive.org has a copy
    ("kdvr.com/news", 406, 406, b"<html>not acceptable</html>"),  # L0040: refused, no copy
    ("ottawasun.com", 403, 403, b"<html>Access denied</html>"),
    ("nationalpost.com", 404, 404, b""), ("heavy.com", 410, 410, b""),
    ("people.com/crime", 429, 429, b"<html>too many requests</html>"),
    ("denverpost.com/2018/12/05", 200, 200, DP_CUSTODY_P),
    ("nzherald.co.nz/world", 200, 200, (PAGES / "nzherald.html").read_bytes()),
    ("thedenverchannel.com/news", 200, 200, (PAGES / "thedenverchannel.html").read_bytes()),
    ("news24.com/news24", 200, 200, (PAGES / "news24.html").read_bytes()),
]


def fake_get(url, headers=None, timeout=None):
    browser = bool(headers and "Mozilla" in headers.get("User-Agent", ""))
    for k, st, st_browser, body in ROUTES:
        if k in url:
            s = st_browser if browser else st
            ctype = "application/json" if body[:1] in (b"{", b"[") else "text/html"
            return s, ctype, body, url
    return 404, "text/html", b"", url


def run(base: Path, slug: str = "christopher-watts-record", llm=None, trafilatura: bool = False, tape: bool = False):
    """The `./lc lookup --name "Christopher Watts" --alias "Chris Watts" --alias "Christopher Lee Watts"
    --dob 1985-05-16 --location "Frederick, Colorado"` run, against the simulated network. Returns (case, stats)."""
    from unittest import mock

    import config
    import crimerecord
    import graph
    import report
    from llm import LLM
    from net import Fetcher
    from store import Case
    with mock.patch.object(config, "CASES_DIR", base):
        c = Case.create("Christopher Watts", "crime", case_name="Christopher Watts: record lookup",
                        aliases=["Chris Watts", "Christopher Lee Watts"], dob="1985-05-16",
                        location="Frederick, Colorado", slug=slug)
        c.autosave = True
        f = Fetcher(c)
        f._raw_get = fake_get
        f.robots_allows = lambda u: True
        f.sleep = lambda s: None
        f.use_trafilatura = trafilatura  # off by default: the built-in extractor alone must carry the run
        llm = llm or LLM(enabled=False)
        if tape:  # as ./lc lookup does (retest 5, F5): record the run for an exact replay
            from datetime import date
            c.meta["run_date"] = date.today().isoformat()
            c.meta["pre_run_leads"] = len(c.leads)
            f.start_tape()
            if llm.enabled:
                llm.start_tape(c)
        stats = crimerecord.run(c, f, llm, budget=40)
        c.save()
        report.write(c)
        graph.write(c)
        extra = {}
        try:
            import dossier
            dossier.write(c)
            extra["dossier.pdf (text drawn into the PDF)"] = "\n".join(dossier.LAST_TEXT)
        except ImportError:
            pass
        import protect
        c.save()
        stats["redaction"] = protect.scan(c, extra)
        c.save()
    return c, stats
