"""Evidence items and the case's catalog files (evidence_items.csv, manifest.json). Plain code, no LLM."""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from store import now_iso, safe_write

KINDS = ("mugshot", "bodycam", "dashcam", "audio911", "interrogation", "confession", "statement", "filing",
         "affidavit", "autopsy", "press", "docket", "hearing", "portal")
PUBLIC_RECORD_STATUSES = ("public-record", "agency-released", "court-filed", "copyrighted-third-party", "unknown")
LICENCES = ("public-domain", "us-gov-work", "cc-by", "cc-by-sa", "cc0", "all-rights-reserved", "unknown")
IDENTITY = ("matched", "namesake?", "not-subject")
SOURCE_TYPES = ("courtlistener", "statecourt", "agency", "mugshot", "youtube", "archive", "muckrock", "press")
COLUMNS = ["item_id", "kind", "title", "url", "source_name", "source_type", "agency_or_court", "case_number",
           "date_published", "date_event", "duration_s", "file_type", "size_bytes", "public_record_status",
           "licence", "use_notes", "sha256", "local_path", "fetched_at", "identity_anchors", "identity_status",
           "protected_people_present", "redaction_needed", "found_by", "parent_id", "notes"]
MONETIZATION = "Monetization needs a separate licence check."


@dataclass
class Item:
    kind: str
    title: str
    url: str
    source_name: str
    source_type: str
    item_id: str = ""
    agency_or_court: str = ""
    case_number: str = ""
    date_published: str = ""
    date_event: str = ""
    duration_s: str = ""
    file_type: str = ""
    size_bytes: str = ""
    public_record_status: str = "unknown"
    licence: str = "unknown"
    use_notes: str = ""
    sha256: str = ""
    local_path: str = ""
    fetched_at: str = ""
    identity_anchors: str = ""
    identity_status: str = "namesake?"
    protected_people_present: str = "False"
    redaction_needed: str = "False"
    found_by: str = ""
    parent_id: str = ""   # a press re-host points at the primary release it copies (retest 5, G1)
    notes: str = ""
    # not written to the CSV: text used for the identity check and redaction scan (title, description, page text)
    context: str = field(default="", repr=False, compare=False)

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        if self.public_record_status not in PUBLIC_RECORD_STATUSES:
            raise ValueError(f"public_record_status must be one of {PUBLIC_RECORD_STATUSES}")
        if self.licence not in LICENCES:
            raise ValueError(f"licence must be one of {LICENCES}")

    @property
    def fetched(self) -> bool:
        return bool(self.sha256)

    def flag(self, name: str) -> bool:
        return str(getattr(self, name)).lower() == "true"

    def row(self) -> dict:
        d = asdict(self)
        d.pop("context", None)
        return d


def _key(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", (url or "").split("#")[0]).rstrip("/").lower()


class Catalog:
    """cases/<slug>/evidence_items.csv + manifest.json. Items are never deleted; a re-found item is updated in place
    (fetch fields are kept)."""

    def __init__(self, case):
        self.case = case
        self.path = case.dir / "evidence_items.csv"
        self.manifest_path = case.dir / "manifest.json"
        self.items: dict[str, Item] = {}
        if self.path.exists():
            with self.path.open(newline="", encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    self.items[r["item_id"]] = Item(**{k: r.get(k, "") or "" for k in COLUMNS
                                                       if k not in ("item_id",)}, item_id=r["item_id"])

    def next_id(self) -> str:
        n = max([int(i[1:]) for i in self.items if re.fullmatch(r"E\d+", i)] or [0]) + 1
        return f"E{n:04d}"

    def find(self, url: str, kind: str = "") -> Item | None:
        k = _key(url)
        return next((i for i in self.items.values() if _key(i.url) == k and (not kind or i.kind == kind)), None)

    def add(self, item: Item) -> Item:
        ex = self.find(item.url, item.kind)
        if ex:
            keep = {k: getattr(ex, k) for k in ("item_id", "sha256", "local_path", "fetched_at", "size_bytes")}
            for f_ in fields(Item):
                v = getattr(item, f_.name)
                if v not in ("", None) and f_.name not in keep:
                    setattr(ex, f_.name, v)
            for k, v in keep.items():
                if v:
                    setattr(ex, k, v)
            return ex
        item.item_id = item.item_id or self.next_id()
        self.items[item.item_id] = item
        return item

    def save(self) -> None:
        red = self.case.redact_output
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        for i in sorted(self.items.values(), key=lambda x: x.item_id):
            row = i.row()
            for k in ("title", "use_notes", "notes", "identity_anchors"):
                row[k] = red(row[k])
            w.writerow(row)
        safe_write(self.path, buf.getvalue())
        safe_write(self.manifest_path, json.dumps(self.manifest(), indent=2))

    def manifest(self) -> dict:
        red = self.case.redact_output
        noise = ((self.case.meta.get("evidence") or {}).get("noise") or {})
        return {"case": self.case.slug, "subject": self.case.subject["name"], "generated_at": now_iso(),
                "notice": MONETIZATION + " Items marked copyrighted-third-party are links only.",
                # retest 5, G3: results that named only the surname, or no anchor of the case: counted, never listed
                "noise_not_listed": {"total": sum(noise.values()), "by_source": noise},
                "items": [{k: (red(v) if k in ("title", "use_notes", "notes") else v) for k, v in i.row().items()}
                          for i in sorted(self.items.values(), key=lambda x: x.item_id)],
                "files": [{"item_id": i.item_id, "local_path": i.local_path, "sha256": i.sha256,
                           "size_bytes": i.size_bytes, "fetched_at": i.fetched_at}
                          for i in sorted(self.items.values(), key=lambda x: x.item_id) if i.fetched]}
