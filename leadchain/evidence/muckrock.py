"""MuckRock: requests that are already completed and their released documents (public site and public API only;
no account actions). Released agency records; reuse terms not established, so links only."""
from __future__ import annotations

from .base import Adapter, kind_from_text
from .model import Item

API = "https://www.muckrock.com/api_v1/foia/"
SITE = "https://www.muckrock.com"


class MuckRock(Adapter):
    name = "muckrock"
    min_interval = 2.0

    def search(self):
        names = self.case.subject_names()
        seen = set()
        for n in names[:2]:
            if self.used >= self.budget:
                break
            data = self.get(API, params={"search": n, "status": "done", "format": "json", "page_size": "20"},
                            purpose=f"completed requests {n}", as_json=True)
            for r in data.get("results", []):
                url = r.get("absolute_url") or ""
                url = url if url.startswith("http") else SITE + url
                if url in seen:
                    continue
                seen.add(url)
                agency = r.get("agency_name") or (r.get("agency") if isinstance(r.get("agency"), str) else "") or ""
                title = r.get("title") or "MuckRock request"
                when = (r.get("datetime_done") or "")[:10]
                ctx = f"{title}. {agency}. {r.get('description') or ''}"[:3000]
                self.add(Item(kind_from_text(title, "press"), f"MuckRock request: {title}", url, "MuckRock", "muckrock",
                              agency_or_court=agency, date_published=when, file_type="html",
                              public_record_status="agency-released", licence="unknown",
                              use_notes="completed public-records request (the request page; released files are listed separately)", found_by="evidence:muckrock",
                              context=ctx), ctx)
                for comm in r.get("communications", []) or []:
                    for fl in comm.get("files", []) or []:
                        furl = fl.get("ffile") or fl.get("url") or ""
                        if not furl:
                            continue
                        ft = furl.lower().rsplit(".", 1)[-1] if "." in furl else ""
                        ftitle = fl.get("title") or furl.rsplit("/", 1)[-1]
                        self.add(Item(kind_from_text(ftitle, "filing", document=ft in ("pdf", "doc", "docx", "txt")), f"{ftitle} (released to MuckRock request: "
                                      f"{title})", furl, "MuckRock", "muckrock", agency_or_court=agency,
                                      date_published=(fl.get("datetime") or when or "")[:10], file_type=ft,
                                      public_record_status="agency-released", licence="unknown",
                                      use_notes="document released by the agency (reuse terms not established)",
                                      found_by="evidence:muckrock", notes=f"request {url}", context=ctx), ctx)
