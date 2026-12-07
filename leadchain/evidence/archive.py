"""Internet Archive (Advanced Search and Metadata APIs): items and collections about the case (court audio,
agency releases, news archives). Files are downloaded only when the item's licence is public domain or Creative
Commons, through the official https://archive.org/download/ links; everything else is a link."""
from __future__ import annotations

import re

from .base import Adapter, kind_from_text
from .model import Item

SEARCH = "https://archive.org/advancedsearch.php"
META = "https://archive.org/metadata/"


def licence_of(url: str) -> str:
    u = (url or "").lower()
    if "/zero/" in u:
        return "cc0"
    if "publicdomain" in u:
        return "public-domain"
    if "creativecommons.org/licenses/by-sa" in u:
        return "cc-by-sa"
    if "creativecommons.org/licenses/by/" in u:
        return "cc-by"
    return "unknown"


class InternetArchive(Adapter):
    name = "archive"
    min_interval = 1.0

    def search(self):
        names = self.case.subject_names()
        q = " OR ".join(f'"{n}"' for n in names[:3])
        data = self.get(SEARCH, params={"q": f"({q})", "fl[]": ["identifier", "title", "date", "mediatype",
                                                                 "licenseurl", "collection", "description", "creator"],
                                        "rows": "40", "output": "json"}, purpose="advanced search", as_json=True)
        docs = (data.get("response") or {}).get("docs", [])
        for d in docs:
            if self.used >= self.budget:
                break
            ident = d.get("identifier")
            if not ident:
                continue
            title = d["title"][0] if isinstance(d.get("title"), list) else d.get("title", ident)
            desc = d["description"][0] if isinstance(d.get("description"), list) else (d.get("description") or "")
            desc = re.sub(r"<[^>]+>", " ", desc)
            lic = licence_of(d.get("licenseurl", ""))
            mt = d.get("mediatype", "")
            ftype = {"movies": "video", "audio": "audio", "texts": "pdf", "image": "image"}.get(mt, mt)
            coll = d.get("collection") or []
            coll = coll if isinstance(coll, list) else [coll]
            news = any(re.search(r"(?i)tvnews|tv_|news", c) for c in coll)
            status = "copyrighted-third-party" if news and lic == "unknown" else (
                "public-record" if lic != "unknown" else "unknown")
            item = self.add(Item(kind_from_text(f"{title} {desc}", "filing" if ftype == "pdf" else "press",
                                                document=ftype == "pdf"), str(title)[:300],
                                 f"https://archive.org/details/{ident}", "Internet Archive", "archive",
                                 date_published=str(d.get("date", ""))[:10], file_type=ftype,
                                 public_record_status=status, licence=lic,
                                 use_notes=("licence " + d.get("licenseurl", "") if lic != "unknown" else
                                            "no licence stated (link only)") + (f"; collection {', '.join(coll[:3])}"
                                                                               if coll else ""),
                                 found_by="evidence:archive", notes=f"identifier={ident}",
                                 context=f"{title}. {desc[:3000]}"), f"{title}. {desc[:3000]}")
            if lic != "unknown" and item.identity_status == "matched":
                self.files(item, ident)

    def files(self, item: Item, ident: str):
        """Point a licensed, matched item at its main original file (the official download link)."""
        meta = self.get(META + ident, purpose=f"metadata {ident}", as_json=True)
        files = [f for f in meta.get("files", []) if f.get("source") == "original"
                 and re.search(r"\.(pdf|mp3|mp4|wav|ogg|m4a|txt)$", f.get("name", ""), re.I)]
        if files:
            best = max(files, key=lambda f: int(f.get("size") or 0))
            item.notes += f"; file={best['name']}; download=https://archive.org/download/{ident}/{best['name']}"
            item.size_bytes = str(best.get("size") or "")
