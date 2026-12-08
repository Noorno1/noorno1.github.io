"""Case storage: case.json, leads.csv, evidence.csv, raw/ and backups.

Rules enforced here:
  * T4 leads are always needs-public-confirm.
  * A lead is verified only with fetched evidence from a T1/T2 source, or
    from two independent (different registered domain) T3 sources.
  * Crime profile: a lead found by an automated name search is verified only
    when its source is identity-MATCHED (full name + DOB/age/location/case
    number, see identity.py). Name-only sources get status "namesake?" and
    are listed as "Possible namesakes (not this person)"; contradicted ones
    are "dead".
  * An account lead also needs a second signal (cross-link, bio match or
    same profile-image hash) before it can be verified.
  * Files are backed up (name.bak-YYYYMMDD-HHMM) before they are changed.
  * Nothing is ever deleted.
"""
from __future__ import annotations

import csv
import io
import json
import re
import shutil
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path

import config
from guardrails import GuardrailError, check_path, redact
from tiers import registered_domain, tier_of

LEAD_COLUMNS = ["lead_id", "parent_ids", "case", "type", "summary", "source_url", "source_tier",
                "status", "confidence", "found_by", "depth", "created_at", "notes"]
EVIDENCE_COLUMNS = ["lead_id", "url", "tier", "kind", "raw_file", "raw_sha256", "fetched_at", "quote"]
TYPES = {"person", "account", "post", "mention", "document", "media", "place", "date", "claim", "company"}
STATUSES = {"open", "expanding", "verified", "dead", "needs-public-confirm", "namesake?", "not-subject"}
# "namesake?" = possible namesake (name + at most one anchor); "not-subject" = rejected by a hard contradiction
NAMESAKE_LABEL = "namesake – not the subject"
# identifiers in a rejected namesake's record (BOP register numbers, case numbers): kept only as hashes
SEAL_ID_RE = re.compile(r"\b\d{5}-\d{3}\b|\b\d{2,4}-?[A-Z]{2,3}-?\d{2,7}\b")


def ref_id(identifier: str) -> str:
    """Hash of an identifier of a rejected namesake's record (lets the answer key find it without printing it)."""
    import hashlib
    return hashlib.sha256(("leadchain:id:" + "".join(identifier.split()).upper()).encode()).hexdigest()[:12]


def scrub_reason(reason: str) -> str:
    """A rejection reason without the other person's data (age, release date, middle initial, other numbers)."""
    r = re.sub(r"\bage \d+\b", "age", reason or "")
    r = re.sub(r"\s*\((?:would be|the date of birth gives)[^)]*\)", "", r)
    r = re.sub(r"\brelease date [^,;]+", "a release date", r)
    r = re.sub(r"different middle initial \([^)]*\)", "different middle initial", r)
    r = re.sub(r"(?<![\w-])\d[\d/.:-]*", "…", r)
    return " ".join(r.split())
# automated subject searches whose hits must pass the identity gate (crime profile)
AUTO_SOURCES = ("record:", "courtlistener", "fbi", "interpol", "un-sanctions", "uk-caselaw", "doj", "ddg", "gdelt",
                "news", "rss", "wikipedia", "wikidata", "wayback", "internet-archive", "chronicling-america", "commons",
                "name:", "footprint", "state:", "cdoc", "seed-pack")
GATED_TYPES = {"claim", "document", "mention", "media"}
TITLE_ONLY = "from the search title only, not fetched"


def is_auto(found_by: str) -> bool:
    """Found by an automated subject search (also when re-fetched by expand: 'expand:ddg')."""
    return (found_by or "").split("expand:", 1)[-1].startswith(AUTO_SOURCES)
PROFILES = {"crime", "sales-prospect", "client-research"}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "case"


# ---------------------------------------------------------------- safe file ops
def backup(path: Path) -> Path | None:
    """Copy path to path.bak-YYYYMMDD-HHMM before it is edited (once per minute)."""
    path = check_path(path)
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    dest = path.with_name(f"{path.name}.bak-{stamp}")
    if not dest.exists():
        import redaction
        case = redaction.case_for(path)
        if case is not None and path.suffix.lower() not in redaction.BINARY_SUFFIXES and path.suffix != ".gz":
            # R4 (v2): a backup inside a case folder is redacted too (an older copy may predate a learned name)
            dest.write_text(redaction.text(case, path.read_text(encoding="utf-8", errors="replace")),
                            encoding="utf-8")
        else:
            shutil.copy2(path, dest)
    return dest


def _through_redactor(path: Path, text: str) -> str:
    """R4 (v2): every text written inside a case folder passes the one redaction layer (redaction.py)."""
    import redaction
    case = redaction.case_for(path)
    return redaction.text(case, text) if case is not None else text


def safe_write(path: Path, text: str) -> Path:
    path = check_path(path, write=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = _through_redactor(path, text)
    if path.exists():
        if path.read_text(encoding="utf-8", errors="replace") == text:
            return path
        backup(path)
    tmp = path.with_name(path.name + ".tmp-write")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path


def safe_append(path: Path, line: str) -> None:
    path = check_path(path, write=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = _through_redactor(path, line)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line if line.endswith("\n") else line + "\n")


# ---------------------------------------------------------------- data classes
@dataclass
class Lead:
    lead_id: str
    parent_ids: str
    case: str
    type: str
    summary: str
    source_url: str = ""
    source_tier: str = "T3"
    status: str = "open"
    confidence: float = 0.3
    found_by: str = "manual"
    depth: int = 0
    created_at: str = field(default_factory=now_iso)
    notes: str = ""

    @property
    def parents(self) -> list[str]:
        return [p for p in self.parent_ids.split(";") if p]


@dataclass
class Evidence:
    lead_id: str
    url: str
    tier: str
    kind: str  # source | corroboration | signal
    raw_file: str = ""
    raw_sha256: str = ""
    fetched_at: str = ""
    quote: str = ""


# ---------------------------------------------------------------- case
class Case:
    def __init__(self, slug: str, base: Path | None = None):
        self.base = Path(base or config.CASES_DIR)
        self.slug = slug
        self.dir = check_path(self.base / slug)
        self.raw_dir = self.dir / "raw"
        self.meta_path = self.dir / "case.json"
        self.leads_path = self.dir / "leads.csv"
        self.evidence_path = self.dir / "evidence.csv"
        if not self.meta_path.exists():
            raise FileNotFoundError(f"no case '{slug}' at {self.dir} (run new-case first)")
        self.meta = json.loads(self.meta_path.read_text())
        if self.meta.get("layout") == "v2":  # v2: evidence.csv is the brief's evidence list; the page ledger moves
            self.evidence_path = self.raw_dir / "evidence-ledger.csv"
        # A1 (retest 4): an older version could put the subject's own surname on the redact list ("Watts" ->
        # "[victim]"). Such entries are removed; the case is marked so the lookup can start it again cleanly.
        if self.meta.get("redact_hashes"):
            import protect
            removed = protect.purge_subject(self.meta["redact_hashes"],
                                            [self.meta["subject"]["name"]] + list(self.meta["subject"].get("aliases", [])))
            if removed:
                self.meta["subject_redaction_damage"] = self.meta.get("subject_redaction_damage", 0) + removed
        self._hash_protected()  # R4 (v2): an older case.json may hold protected names in clear: hashed now
        import redaction
        redaction.register(self)
        self.leads: dict[str, Lead] = {}
        self.evidence: list[Evidence] = []
        self._load()
        self._dirty = False
        self._raw_cache: dict[str, str] = {}
        # when True (set by jobs), leads.csv and evidence.csv are rewritten after every new lead or
        # evidence row, so an interrupted run keeps everything found so far
        self.autosave = False

    # -- creation
    @classmethod
    def create(cls, name: str, profile: str, case_name: str = "", aliases=(), usernames=(),
               dob: str = "", age_range: str = "", location: str = "", employer: str = "",
               role: str = "", company: str = "", domain: str = "", slug: str = "",
               base: Path | None = None, country: str = "", case_numbers=(), court: str = "", judge: str = "",
               facility: str = "", custody: str = "", custody_state: str = "", sentence: str = "") -> "Case":
        if profile not in PROFILES:
            raise ValueError(f"profile must be one of {sorted(PROFILES)}")
        base = Path(base or config.CASES_DIR)
        slug = slug or slugify(case_name or company or name)
        d = check_path(base / slug, write=True)
        if (d / "case.json").exists():
            raise FileExistsError(f"case '{slug}' already exists at {d}")
        (d / "raw").mkdir(parents=True, exist_ok=True)
        (d / "jobs").mkdir(exist_ok=True)
        if not role:
            role = "business-contact" if profile == "sales-prospect" else "unknown"
        import intl
        cc = intl.resolve(country) or intl.resolve(location) or ""
        meta = {
            "slug": slug, "case_name": case_name or name, "profile": profile, "created_at": now_iso(),
            "subject": {"name": name, "aliases": list(aliases), "usernames": list(usernames),
                        "dob": dob, "age_range": age_range, "location": location,
                        "employer": employer, "role": role, "country": cc,
                        "case_numbers": [x for x in case_numbers if x],
                        # known case facts: identity anchors (and contradictions) for namesake checks
                        "court": court, "judge": judge, "facility": facility, "custody": custody,
                        "custody_state": custody_state, "sentence": sentence},
            "business": {"name": company, "domain": domain},
            "people": [], "protected": [], "photos": [],
        }
        safe_write(d / "case.json", json.dumps(meta, indent=2))
        c = cls(slug, base)
        root_type = "company" if profile == "sales-prospect" and company else "person"
        root_summary = (f"{company} (company); decision-maker: {name}" if root_type == "company"
                        else f"{name} — case subject ({role})")
        c.add_lead(root_type, root_summary, parents=[], found_by="new-case", depth=0,
                   confidence=1.0, notes=f"location={location}; employer={employer}; age={age_range or dob}")
        c.save()
        return c

    # -- io
    def _load(self):
        if self.leads_path.exists():
            with self.leads_path.open(newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    row["confidence"] = float(row.get("confidence") or 0)
                    row["depth"] = int(row.get("depth") or 0)
                    lead = Lead(**{k: row.get(k, "") for k in LEAD_COLUMNS})
                    self.leads[lead.lead_id] = lead
        src = self.evidence_path
        if not src.exists() and self.meta.get("layout") == "v2":  # a case switched to v2: read the old ledger once
            old = self.dir / "evidence.csv"
            if old.exists() and old.read_text(encoding="utf-8").startswith(",".join(EVIDENCE_COLUMNS)):
                src = old
        if src.exists():
            with src.open(newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    self.evidence.append(Evidence(**{k: row.get(k, "") for k in EVIDENCE_COLUMNS}))

    def _csv(self, columns, rows) -> str:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)
        return buf.getvalue()

    def save(self, recompute: bool = True):
        if recompute:
            self.recompute_statuses()
        self._seal_rejected()
        if self.meta.get("redact_hashes"):  # the subject is never protected: remembered as damage (retest 4, A1)
            import protect
            removed = protect.purge_subject(self.meta["redact_hashes"], self.subject_names())
            if removed:
                self.meta["subject_redaction_damage"] = self.meta.get("subject_redaction_damage", 0) + removed
        if self.meta.get("redact_hashes"):  # names found on later pages: redact them in earlier leads too
            for lead in self.leads.values():
                lead.summary, lead.notes = self.redact_output(lead.summary), self.redact_output(lead.notes)
            for e in self.evidence:
                e.quote = self.redact_output(e.quote)
        rows = []
        for lead in sorted(self.leads.values(), key=lambda l: l.lead_id):
            d = asdict(lead)
            d["confidence"] = f"{float(lead.confidence):.2f}"
            rows.append(d)
        safe_write(self.leads_path, self._csv(LEAD_COLUMNS, rows))
        safe_write(self.evidence_path, self._csv(EVIDENCE_COLUMNS, [asdict(e) for e in self.evidence]))
        self._hash_protected()
        safe_write(self.meta_path, json.dumps(self.meta, indent=2))

    def reset_for_rerun(self, reason: str) -> Path:
        """Start the case again with the same subject and facts. Nothing is deleted: the whole case folder is first
        copied to cases/<slug>.bak-YYYYMMDD-HHMM/, then leads.csv, evidence.csv and raw/ are renamed to
        *.bak-YYYYMMDD-HHMM inside the case. Used when the stored text itself is damaged (A1: an older redactor
        replaced the subject's name, so the saved pages no longer contain it)."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        dest = self.base / f"{self.slug}.bak-{stamp}"
        i = 1
        while dest.exists():
            dest = self.base / f"{self.slug}.bak-{stamp}-{i}"
            i += 1
        shutil.copytree(self.dir, dest)
        for p in (self.leads_path, self.evidence_path, self.raw_dir):
            if p.exists():
                q = p.with_name(f"{p.name}.bak-{stamp}")
                j = 1
                while q.exists():
                    q = p.with_name(f"{p.name}.bak-{stamp}-{j}")
                    j += 1
                p.rename(q)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        keep = ("slug", "case_name", "profile", "created_at", "subject", "business", "people", "protected", "photos",
                "redact_hashes")
        resets = self.meta.get("resets", []) + [{"at": now_iso(), "reason": reason, "backup": dest.name}]
        self.meta = {k: self.meta[k] for k in keep if k in self.meta}
        self.meta["resets"] = resets
        self.leads, self.evidence, self._raw_cache = {}, [], {}
        s = self.subject
        self.add_lead("person", f"{s['name']} — case subject ({s.get('role', 'unknown')})", parents=[],
                      found_by="new-case", depth=0, confidence=1.0,
                      notes=f"location={s.get('location', '')}; employer={s.get('employer', '')}; "
                            f"age={s.get('age_range') or s.get('dob', '')}")
        self.save()
        return dest

    def _seal_rejected(self):
        """A namesake rejected as not the subject is somebody else: keep a count and the reason, withhold the rest
        (name details, age, register number, facility, release date, page title, quotes). Identifiers are kept only
        as hashes (ids=), the summary only as a reference."""
        import hashlib
        import identity
        for lead in self.leads.values():
            if lead.status != "not-subject" or "sealed=" in (lead.notes or ""):
                continue
            quotes = " ".join(e.quote or "" for e in self.evidence_for(lead.lead_id))
            reason = scrub_reason(identity.rejection_reason(lead.notes)) or "contradiction"
            ids = sorted({ref_id(m.group(0)) for m in SEAL_ID_RE.finditer(f"{lead.summary} {lead.notes} {quotes}")})
            ref = hashlib.sha256(f"leadchain:{lead.summary}|{lead.source_url}".encode()).hexdigest()[:12]
            dom = registered_domain(lead.source_url) if lead.source_url.startswith("http") else "source"
            lead.summary = f"Rejected record from {dom}: {NAMESAKE_LABEL} (details withheld; ref {ref})"
            lead.notes = (f"identity=mismatch (full name, {reason}); rejected={reason}; sealed={ref}"
                          + (f"; ids={','.join(ids)}" if ids else ""))
            for e in self.evidence_for(lead.lead_id):
                e.quote = f"[withheld: rejected namesake, ref {ref}]"

    def seal_namesake_urls(self) -> list[dict]:
        """v2: a rejected namesake is never listed. Its address (whose slug often carries the other person's details)
        is replaced by sealed:<hash> in the lead and its evidence rows; the hash is remembered so the same address
        found again maps to this one sealed record. Returns [{ref, url_sha256, domain, reason}] for sealed.jsonl.
        (The redacted page itself stays in raw/tape/, the run's replay record, which is never published.)"""
        import hashlib
        import identity
        sealed = self.meta.setdefault("sealed_urls", {})
        out = []
        for l in sorted(self.leads.values(), key=lambda l: l.lead_id):
            if l.status != "not-subject":
                continue
            if l.source_url.startswith("http"):
                h = hashlib.sha256(l.source_url.encode()).hexdigest()
                sealed.setdefault(h, l.lead_id)
                dom = registered_domain(l.source_url)
                for e in self.evidence_for(l.lead_id):
                    e.url = f"sealed:{h[:16]}"
                l.source_url = f"sealed:{h[:16]}"
                l.notes = (l.notes or "") + f"; domain={dom}"
            m = re.search(r"sealed=([0-9a-f]+)", l.notes or "")
            d = re.search(r"domain=([^;]+)", l.notes or "")
            h16 = l.source_url.split(":", 1)[1] if l.source_url.startswith("sealed:") else ""
            out.append({"lead_id": l.lead_id, "ref": m.group(1) if m else "", "url_sha256_16": h16,
                        "domain": d.group(1).strip() if d else "", "reason":
                        scrub_reason(identity.rejection_reason(l.notes)) or "contradiction"})
        self._dirty = True
        return out

    # -- properties
    @property
    def profile(self) -> str:
        return self.meta["profile"]

    @property
    def subject(self) -> dict:
        return self.meta["subject"]

    @property
    def redact_mode(self) -> str:
        return "business" if self.profile == "sales-prospect" else "strict"

    def business_domains(self) -> tuple[str, ...]:
        d = (self.meta.get("business") or {}).get("domain", "")
        return (registered_domain(d),) if d else ()

    def subject_names(self) -> list[str]:
        return [self.subject["name"]] + list(self.subject.get("aliases", []))

    def protected(self) -> list[dict]:
        return self.meta.get("protected", [])

    def clean(self, text: str, source_url: str = "") -> str:
        """Redact text for storage in a lead or report."""
        biz = self.business_domains()
        on_biz = bool(source_url) and biz and registered_domain(source_url) in biz
        mode = "business" if (self.redact_mode == "business" and on_biz) else "strict"
        if text and self.profile != "sales-prospect":  # minors, victims' relatives, private witnesses join the list
            import protect
            review: list[str] = []
            protect.remember(self, protect.detect(text, self.subject_names(), review))
            if review:  # a bare shared surname in a protected-person pattern: kept, the sentence marked for review
                queue = self.meta.setdefault("redact_review", [])
                for sent in review:
                    sent = self.redact_output(sent)[:300]
                    if sent not in queue and len(queue) < 100:
                        queue.append(sent)
        out = redact(text, mode=mode, business_domains=biz, protected=self.protected())[0]
        return self.redact_output(out)

    def redact_output(self, text: str) -> str:
        """The one redaction pass every output goes through (report, record sheet, PDF, graph, Obsidian note,
        LLM summary): protected names from the hashed redact list and the add-person list. No address regexes."""
        hashes = self.meta.get("redact_hashes") or {}
        plain = [p for p in self.protected() if p.get("redact_as") and p.get("name")]
        if not text or not (hashes or plain):
            return text
        import protect
        return protect.redact(text, hashes, plain)[0]

    # -- people
    def add_person(self, name: str, role: str, redact_as: str = "", aliases=()):
        """Officials and public figures are stored by name. A protected person (victim, minor, relative, witness,
        private) is stored as HASHES only (R4, v2): their name and aliases go on the hashed redact list with the
        label to show, and case.json keeps {name_hash, role, redact_as}, never the name."""
        from guardrails import PROTECTED_ROLES
        import protect
        h = protect._h(name)
        self.meta.setdefault("people", [])
        self.meta["people"] = [p for p in self.meta["people"]
                               if p.get("name_hash") != h and (p.get("name") or "").lower() != name.lower()]
        if role in PROTECTED_ROLES:
            if not redact_as and role in {"minor", "child"}:
                redact_as = "[child victim]"
            if not redact_as and role == "relative":
                redact_as = "[relative]"
            self._hash_person(name, list(aliases), role, redact_as)
            entry = {"name_hash": h, "alias_hashes": [protect._h(a) for a in aliases], "role": role,
                     "redact_as": redact_as}
            self.meta["people"].append(entry)
            prot = [p for p in self.meta.get("protected", [])
                    if p.get("name_hash") != h and (p.get("name") or "").lower() != name.lower()]
            prot.append(dict(entry))
            self.meta["protected"] = prot
        else:
            self.meta["people"].append({"name": name, "role": role, "aliases": list(aliases)})
        self._dirty = True

    def _hash_person(self, name: str, aliases: list, role: str, redact_as: str = ""):
        import protect
        prole = {"child": "minor", "private": "witness"}.get(role, role)
        if prole not in protect.LABEL:
            prole = "witness"
        for n in [name, *aliases]:
            protect.remember(self, [(n, prole)])
            if redact_as:
                hashes = self.meta.setdefault("redact_hashes", {})
                for v in protect.variants(n, self.subject_names()):
                    hashes[protect._h(v)] = redact_as

    def _hash_protected(self):
        """Protected entries written by an older version with the name in clear: hash them, drop the name."""
        from guardrails import PROTECTED_ROLES
        import protect
        changed = False
        for key in ("protected", "people"):
            for p in self.meta.get(key, []) or []:
                if p.get("name") and (key == "protected" or p.get("role") in PROTECTED_ROLES):
                    if self.meta.get("subject"):
                        self._hash_person(p["name"], list(p.get("aliases", []) or []), p.get("role", "witness"),
                                          p.get("redact_as", ""))
                    p["name_hash"] = protect._h(p["name"])
                    p["alias_hashes"] = [protect._h(a) for a in p.get("aliases", []) or []]
                    p.pop("name", None)
                    p.pop("aliases", None)
                    changed = True
        if changed:
            self._dirty = True

    # -- leads
    def next_id(self) -> str:
        n = max([int(i[1:]) for i in self.leads] or [0]) + 1
        return f"L{n:04d}"

    def find(self, source_url: str = "", summary: str = "", type_: str = "") -> Lead | None:
        for l in self.leads.values():
            if source_url and l.source_url == source_url and (not type_ or l.type == type_) \
                    and (not summary or l.summary == summary):
                return l
            if not source_url and summary and l.summary == summary:
                return l
        return None

    def add_lead(self, type_: str, summary: str, parents: list[str], source_url: str = "",
                 found_by: str = "manual", depth: int | None = None, confidence: float = 0.3,
                 notes: str = "", status: str = "open", dedupe: bool = True) -> Lead:
        if type_ not in TYPES:
            raise ValueError(f"type must be one of {sorted(TYPES)}")
        if status not in STATUSES:
            raise ValueError(f"status must be one of {sorted(STATUSES)}")
        summary = self.clean(" ".join(summary.split()), source_url)[:600]
        notes = self.clean(notes, source_url)[:1000]
        sealed = self.meta.get("sealed_urls") or {}
        if source_url and sealed:  # v2: a sealed namesake's address comes back: it stays the one sealed record
            import hashlib
            sid = sealed.get(hashlib.sha256(source_url.encode()).hexdigest())
            if sid in self.leads:
                return self.leads[sid]
        if dedupe:
            ex = self.find(source_url=source_url, summary=summary, type_=type_) if source_url else self.find(summary=summary)
            if ex:
                for p in parents:
                    if p and p not in ex.parents:
                        ex.parent_ids = ";".join(ex.parents + [p])
                return ex
        for p in parents:
            if p not in self.leads:
                raise KeyError(f"parent {p} does not exist")
        if depth is None:
            depth = min([self.leads[p].depth for p in parents] or [-1]) + 1
        tier = tier_of(source_url) if source_url else "T3"
        if (found_by or "").startswith("robin"):  # D4: a dark-web lead is T4 whatever its address says
            tier = "T4"
        lead = Lead(self.next_id(), ";".join(parents), self.slug, type_, summary, source_url, tier,
                    status, round(confidence, 2), found_by, depth, now_iso(), notes)
        if tier == "T4":
            lead.status = "needs-public-confirm"
        self.leads[lead.lead_id] = lead
        self._dirty = True
        self._autosave()
        return lead

    def _autosave(self):
        if self.autosave:
            self.save(recompute=False)

    def link(self, parent: str, child: str):
        if parent not in self.leads or child not in self.leads:
            raise KeyError("both leads must exist")
        c = self.leads[child]
        if parent not in c.parents:
            c.parent_ids = ";".join(c.parents + [parent])

    def children(self, lead_id: str) -> list[Lead]:
        return [l for l in self.leads.values() if lead_id in l.parents]

    def add_evidence(self, lead_id: str, url: str, kind: str = "source", raw: dict | None = None,
                     quote: str = "") -> Evidence:
        raw = raw or {}
        for e in self.evidence:
            if e.lead_id == lead_id and e.url == url and e.kind == kind:
                return e
        ev = Evidence(lead_id, url, tier_of(url), kind, raw.get("raw_file", ""), raw.get("sha256", ""),
                      raw.get("fetched_at", ""), self.clean(quote, url)[:400])
        self.evidence.append(ev)
        self._autosave()
        return ev

    def evidence_for(self, lead_id: str) -> list[Evidence]:
        return [e for e in self.evidence if e.lead_id == lead_id]

    # -- verification rule
    # -- identity gate
    def _raw_text(self, lead: Lead) -> str:
        out = []
        for e in self.evidence_for(lead.lead_id):
            if not e.raw_file:
                continue
            if e.raw_file not in self._raw_cache:
                p = self.dir / e.raw_file
                txt = p.read_text(encoding="utf-8", errors="replace").split("\n---\n", 1)[-1] if p.exists() else ""
                self._raw_cache[e.raw_file] = txt.split("=== MAIN ARTICLE TEXT ===", 1)[-1] if txt else ""
            out.append(self._raw_cache[e.raw_file])
        return "\n".join(x for x in out if x)

    def identity_of(self, lead: Lead) -> str | None:
        """'matched' | 'namesake?' | 'mismatch' | 'unconfirmed', or None when the gate does not apply."""
        if self.profile != "crime":
            return None
        import identity
        tag = identity.parse_note(lead.notes)
        if tag and TITLE_ONLY in identity.reason_of(lead.notes) and any(e.raw_sha256 for e in self.evidence_for(lead.lead_id)):
            lead.notes = self.strip_identity(lead.notes)  # the page is fetched now: judge the page, not the title
            tag = None
        if tag:
            return tag
        if lead.type not in GATED_TYPES or not is_auto(lead.found_by):
            return None
        for pid in lead.parents if lead.type == "claim" else []:  # claims inherit their source page's verdict
            p = self.leads.get(pid)
            if p is not None and p.type in GATED_TYPES:
                t = __import__("identity").parse_note(p.notes)
                if t:
                    return t
        import identity
        if not any(e.raw_sha256 for e in self.evidence_for(lead.lead_id)):
            # A2 (retest 4): an unfetched search hit that names the subject in full is judged on its title: a
            # contradiction there is not-subject; fewer than two anchors is a possible namesake (never matched).
            if not lead.summary or lead.type not in ("mention", "document"):
                return "unconfirmed"
            # the title and the words of the address ("…/christopher-watts-high-risk-offender")
            st, why = identity.assess(identity.subject_identifiers(self),
                                      f"{lead.summary}. {identity.url_words(lead.source_url)}", url=lead.source_url)
            if why and why[-1] == "full name not found":
                return "unconfirmed"  # nothing fetched yet: decide later
            if st == "matched":
                st, why = "namesake?", why + ["a search title alone never matches"]
            mark = TITLE_ONLY
            why = (why[:-1] + [mark, why[-1]]) if st == "mismatch" else why + [mark]
            lead.notes = (lead.notes + "; " if lead.notes else "") + identity.note(st, why)
            return st
        text = self._raw_text(lead)
        if not text:
            return "unconfirmed"
        st, why = identity.page_verdict(identity.subject_identifiers(self), text, url=lead.source_url)
        lead.notes = (lead.notes + "; " if lead.notes else "") + identity.note(st, why)
        return st

    @staticmethod
    def strip_identity(notes: str) -> str:
        """Notes without their identity tag (and its rejected= part)."""
        tag_re = (r"(?:;\s*)?identity[= ](?:matched|namesake\?|unconfirmed|mismatch)(?:\s*\((?:[^()]|\([^()]*\))*\))?"
                  r"(?:; rejected=[^;|]*)?")
        return re.sub(tag_re, "", notes or "", count=1).strip("; ")

    def reassess_identity(self) -> int:
        """Re-check automated pages that were only possible matches (or unconfirmed) against the case facts learned
        since (case number, court, facility, sentence). Claims under a re-tagged page follow it. Returns changes."""
        if self.profile != "crime":
            return 0
        import identity
        ids = identity.subject_identifiers(self)
        changed = 0
        self.last_reassessed_matched = []
        tag_re = r"identity[= ](?:namesake\?|unconfirmed|mismatch)(?:\s*\((?:[^()]|\([^()]*\))*\))?(?:; rejected=[^;|]*)?"
        for lead in list(self.leads.values()):
            old = identity.parse_note(lead.notes)
            # possible matches, unconfirmed pages, and fetched pages where the name was not found in full (an alias
            # or short name with an anchor can match now); never a rejected namesake (a hard contradiction)
            title_only = TITLE_ONLY in identity.reason_of(lead.notes)
            retry = old in ("namesake?", "unconfirmed") or (
                old == "mismatch" and ("full name not found" in identity.reason_of(lead.notes) or title_only))
            # a page verified by agreement is re-checked too (retest 5, F1): with the facts its sources agree on it
            # can match on two anchors, and only a matched page teaches its own facts
            if lead.type not in ("document", "mention") or not retry or not is_auto(lead.found_by) \
                    or (lead.status == "verified" and "verified by agreement" not in (lead.notes or "")) \
                    or (lead.status == "not-subject" and not title_only):
                continue
            text = self._raw_text(lead)
            if not text:
                continue
            st, why = identity.page_verdict(ids, text, url=lead.source_url)
            if (st == old or (st == "mismatch" and old == "mismatch")) and not title_only:
                continue
            tag = identity.note(st, why)
            lead.notes = re.sub(tag_re, tag, lead.notes, count=1)
            lead.notes = lead.notes.replace(" | subject not named in full", "")
            for ch in self.children(lead.lead_id):
                if ch.type == "claim" and identity.parse_note(ch.notes) == old:
                    ch.notes = re.sub(tag_re, f"identity={st}", ch.notes, count=1)
            if st == "mismatch":  # a contradiction found with the new facts: rejected, kept, labelled
                lead.status = "not-subject"
            elif lead.status in ("namesake?", "dead") and not self._gone(lead):
                lead.status = "open"
            if st == "matched":
                self.last_reassessed_matched.append(lead.lead_id)
            changed += 1
        return changed

    def _gone(self, lead) -> bool:
        return "404/410" in (lead.notes or "")

    def _page_identity_by_raw(self) -> dict:
        """raw file -> identity verdicts of the page lead(s) that fetched it."""
        import identity
        out: dict[str, set] = {}
        for e in self.evidence:
            l = self.leads.get(e.lead_id)
            if e.kind == "source" and e.raw_file and l is not None and l.type in ("document", "mention"):
                t = identity.parse_note(l.notes)
                if t:
                    out.setdefault(e.raw_file, set()).add(t)
        return out

    def agreement(self, lead: Lead) -> tuple[int, bool]:
        """(independent reputable domains that state this claim, whether one of them is an identity-matched page).
        Reputable = a fetched T1 (court/government) or T2 (established news) copy; Wayback copies count as the
        original publisher."""
        pages = self._page_identity_by_raw()
        doms, matched = set(), False
        for e in self.evidence_for(lead.lead_id):
            if not e.raw_sha256 or e.kind not in ("source", "corroboration") or e.tier not in ("T1", "T2"):
                continue
            ids = pages.get(e.raw_file, set())
            if "mismatch" in ids:
                continue
            m = re.search(r"/web/\d+[a-z_]*/(https?://.+)$", e.url)
            doms.add(registered_domain(m.group(1) if m else e.url))
            matched = matched or "matched" in ids
        return len(doms), matched

    def verified_by_agreement(self, lead: Lead) -> str:
        """Bug 7: a claim whose own page is only a possible match (or unconfirmed) is still verified, as Tier 2, when
        two or more independent reputable sources state the same fact and at least one of them is identity-matched
        to the subject. Returns the basis, or ''."""
        if lead.type != "claim":
            return ""
        n, matched = self.agreement(lead)
        if n >= 2 and matched:
            return f"Tier 2 by agreement: {n} independent reputable sources state this fact, one identity-matched"
        return ""

    def verification_basis(self, lead: Lead) -> tuple[bool, str]:
        cert = re.search(r"\bcertainty=(\w+)", lead.notes or "")
        if cert and cert.group(1) != "fact":  # A3 (retest 4): a reported possibility is never verified
            return False, f"certainty={cert.group(1)}: only a stated fact (certainty=fact) can be verified"
        evs = [e for e in self.evidence_for(lead.lead_id) if e.raw_sha256]
        if lead.source_tier == "T4":
            return False, "T4 source (needs public confirmation)"
        strong = [e for e in evs if e.tier in ("T1", "T2") and e.kind != "signal"]
        t3_domains = {registered_domain(e.url) for e in evs if e.tier == "T3" and e.kind != "signal"}
        ok = bool(strong) or len(t3_domains) >= 2
        basis = (f"{strong[0].tier} source {strong[0].url}" if strong
                 else f"{len(t3_domains)} independent T3 sources" if t3_domains else "no fetched evidence")
        if lead.type == "account":
            signals = [e for e in self.evidence_for(lead.lead_id) if e.kind == "signal"]
            if not signals:
                return False, "username match only: needs a second signal (cross-link, bio match, image hash)"
            ok = ok or (len(t3_domains) >= 1 and len({registered_domain(s.url) for s in signals} - t3_domains) >= 1)
            basis += f"; {len(signals)} confirming signal(s)"
        ident = self.identity_of(lead) if evs else None
        if ident in ("namesake?", "unconfirmed"):
            agreed = self.verified_by_agreement(lead)
            if agreed:
                return True, agreed
        if ident is not None and ident != "matched":
            return False, (f"identity {ident}: the source does not match the subject's full name plus a date of "
                           f"birth, age, location or case number")
        if ident == "matched":
            basis += "; identity matched"
        return ok, basis

    def recompute_statuses(self):
        for lead in self.leads.values():
            if (lead.found_by or "").startswith("robin"):
                lead.source_tier = "T4"  # D4: never verified, whatever else agrees with it
            if lead.source_tier == "T4":
                lead.status = "needs-public-confirm"
                continue
            if lead.status == "dead":
                continue
            ident = self.identity_of(lead) if any(e.raw_sha256 for e in self.evidence_for(lead.lead_id)) \
                or __import__("identity").parse_note(lead.notes) \
                or (lead.type in ("mention", "document") and is_auto(lead.found_by)) else None
            if ident == "mismatch":
                why = __import__("identity").reason_of(lead.notes)
                if "full name not found" in why:  # a fetched page that does not name the subject: open, not dead
                    if lead.status in ("namesake?", "not-subject"):
                        lead.status = "open"
                else:  # a different person with the same name: kept, labelled, never counted
                    lead.status = "not-subject"
                    lead.confidence = min(float(lead.confidence), 0.1)
                continue
            if ident == "namesake?" and not self.verified_by_agreement(lead):
                lead.status = "namesake?"
                lead.confidence = min(float(lead.confidence), 0.3)
                continue
            if lead.status in ("namesake?", "not-subject"):  # the verdict changed (new case facts): start again
                lead.status = "open"
            ok, _ = self.verification_basis(lead)
            if ok and lead.status in ("open", "expanding", "verified"):
                lead.status = "verified"
                lead.confidence = max(float(lead.confidence), 0.8)
            elif not ok and lead.status == "verified":
                lead.status = "open"
            if lead.status == "verified" and ident in ("namesake?", "unconfirmed") and self.verified_by_agreement(lead):
                if "verified by agreement" not in lead.notes:
                    lead.notes = (lead.notes + "; " if lead.notes else "") + "verified by agreement"
                if lead.source_tier == "T3":
                    lead.source_tier = "T2"  # promoted: the fact is carried by reputable sources
                    if "tier=T2 by agreement" not in lead.notes:
                        lead.notes += "; tier=T2 by agreement"
        self._promote_pages_by_agreement()
        self._seal_rejected()  # before any output is built from the leads

    def _promote_pages_by_agreement(self):
        """An established-news or official page that was only a possible match (or unconfirmed) is verified when two
        or more of its claims are verified by agreement with identity-matched sources: it is coverage of this case."""
        if self.profile != "crime":
            return
        import identity
        for lead in self.leads.values():
            if lead.type not in ("document", "mention") or lead.source_tier not in ("T1", "T2") \
                    or lead.status not in ("open", "namesake?") or not any(e.raw_sha256 for e in self.evidence_for(lead.lead_id)):
                continue
            if identity.parse_note(lead.notes) not in ("namesake?", "unconfirmed"):
                continue
            agreed = [c for c in self.children(lead.lead_id)
                      if c.type == "claim" and c.status == "verified" and c.source_url == lead.source_url]
            if len(agreed) >= 2:
                lead.status = "verified"
                lead.confidence = max(float(lead.confidence), 0.7)
                if "verified by agreement" not in lead.notes:
                    lead.notes += f"; verified by agreement ({len(agreed)} of its facts agree with matched sources)"

    def set_status(self, lead_id: str, status: str, note: str = ""):
        if status not in STATUSES:
            raise ValueError(f"status must be one of {sorted(STATUSES)}")
        lead = self.leads[lead_id]
        if lead.source_tier == "T4" and status != "needs-public-confirm":
            raise GuardrailError("T4 leads are always needs-public-confirm")
        if status == "verified":
            ok, basis = self.verification_basis(lead)
            if not ok:
                raise GuardrailError(f"{lead_id} cannot be verified: {basis}. Needs a fetched T1/T2 "
                                     f"source or two independent T3 sources.")
        lead.status = status
        if note:
            lead.notes = (lead.notes + " | " if lead.notes else "") + note


def list_cases(base: Path | None = None) -> list[str]:
    base = Path(base or config.CASES_DIR)
    return sorted(p.name for p in base.iterdir() if (p / "case.json").exists()) if base.exists() else []
