# LeadChain v2: design

One command, one case, one bounded run:

```sh
./lc run --name "Full Name" --profile crime|sales-prospect|client-research [--role subject] [--alias A] \
         [--maiden M] [--married M] [--dob YYYY-MM-DD] [--location "City, State"] [--case-number N] \
         [--company C --domain example.com] [--minutes 18] [--no-llm] [--refresh]
./lc replay <slug>          # the same run from its tapes only: no network, no Qwen
```

Exit codes: **0** ok · **2** low coverage (under 50% of the critical facts verified) · **3** a protected name on disk
or another rule broken · **5** replay differs from the live run.

The goal: one run on a real case gives a dossier a crime-documentary writer can trust. "Trust" is defined in code.
- A fact is shown as verified only when a primary (T1) source, or two independent sources, name the subject in
  full with two identity anchors and no contradiction.
- Nothing about a namesake or a protected person is ever listed.

## 1. Why the old runs failed (root causes) and what replaced them

| | Root cause in v1 | v2 design | Code |
|---|---|---|---|
| R1 | Discovery and back-offs ate the time; pages were never read | Phased budget with a hard discovery cap, a guaranteed read phase, parallel per-host reading, fail-fast hosts, page cache | `pipeline.py` (`Budget`, `discover`, `read`), `net.py` (`prefetch`, per-host locks, `fast_fail`, thread deadlines) |
| R2 | "Last token = surname"; no maiden/married names, captions or initials | A name model per subject | `names.py`, used by `identity.name_spans` |
| R3 | Role stayed "unknown", so the evidence step refused | Role inferred from verified sources, else taken from `--role` | `role.py` |
| R4 | Redaction was done per writer; caches, tapes, URLs and backups leaked | One redaction layer under every write, hashes-only storage, final scan of the whole folder | `redaction.py`, `store.safe_write`/`safe_append` |
| R5 | Live and replay disagreed (clock, Qwen, order, unrecorded fetches) | Sorted ranking, serial analysis, frozen date, Qwen cache by prompt hash, the live run parses the taped bytes | `pipeline.py`, `net.recorded_form` |
| R6 | Dark web never ran (compose file / service name mismatch) | Compose resolver, health check, "dark web skipped: reason" | `darkweb.py`, `robin_safe/` |
| R7 | Surname-only and anchorless pages filled the case | Noise gate before any lead is made, plus a noise pass; counts in the manifest | `pipeline.make_gate`, `pipeline.drop_noise`, `ingest.ingest_url(gate=)` |

## 2. The run

```
plan ─► DISCOVER ─► rank ─► READ ─► ANALYSE ─► SECOND HOP ─► role ─► evidence ─► dark web ─► outputs ─► re-redact ─► scan
        ≤25%                ≤55%    ≤80%       ≤90%                  ≤95%        (if on)
```

The percentages are the cumulative share of the budget (default 18 minutes; the brief says under 20) at which each
phase must end. A phase can finish early; it can never use a later phase's time.

### Discover (R1, R5)
Producers run in parallel threads, each with its own deadline at 25% of the budget. A producer that hangs is cut;
the run goes on. Producers are **pure**: they return candidates and make no leads. They are, in this order of
expected yield:

1. **CourtListener** (v4 search, opinions and RECAP, with `COURTLISTENER_TOKEN`): only items whose caption carries
   the subject's family name.
2. **Primary documents** (`primarydocs`): court and DA document addresses that carry the case number (only when
   a case number is known). They are run again after analysis if a case number was learned.
3. **Wikipedia** (accepted only when the article names the subject in full and passes the page verdict). Its
   **references** become candidates: Wikipedia is a map, never a citation.
4. **Press**: DuckDuckGo HTML, GDELT, Google News RSS. Reputable press is credited as press (T2), never primary.
5. **Mugshot aggregators**: listed as T4 mentions (needs-public-confirm, do not publish), never fetched.

DOC/BOP locators, state appellate courts (Wayback `id_` snapshots where robots.txt blocks) and the evidence sources
(agency releases, official YouTube) run in the second hop and the evidence step, because they need facts learned
from the first pages (state, case number, facility).

**Ranking.** Each candidate gets a score: a base by kind (court opinion 100, court document 96, docket 90, DOC record
88, agency 80, official video 70, Wikipedia 65, Wikipedia reference 55, press 45, search result 40, other 20,
aggregator 2), plus a tier bonus, plus title signals: +15 for the full name, −10 for the surname only, +12 for a
case number, +6 for the jurisdiction. They are sorted by `(-score, canonical URL)`, a total order, so the same
input always gives the same list.

### Read (R1)
The best 80 candidates are fetched in parallel, with **one lane per host** (8 workers):
- per-host spacing and robots.txt still hold;
- a host that answers 401 or 429 (or a 403 to the browser-like retry) is marked unavailable and its lane stops at
  once: no back-off sleeps, and other lanes never wait for it;
- bodies go into a memo, and nothing is parsed or recorded here. The memo is consumed later, in rank order, by
  `Fetcher.get`, which logs and tapes each page then. This is what keeps parallel reading deterministic.

**Page cache.** A rerun answers from the redacted pages earlier runs taped (`raw/tape/`, at most 30 days old), so
it is fast and reads the same bytes. `--refresh` turns it off.

### Analyse (R2, R7)
Analysis is serial, in rank order. Each page passes the **noise gate** before any lead is made:
- no first AND last name of the subject (any alias, maiden or married name, nickname, "Family, Given", a
  caption): **dropped**, counted as `surname only` or `subject not named`;
- the full name but no strong anchor (date of birth, case number, county/city, judge, facility…): **deferred**.
  It is checked again at the end, because anchors grow as facts are learned. If still unanchored, it is counted
  as `no anchor`.

A second **noise pass** removes items that older modules add straight to the case: search titles, GDELT headlines
and dead references that name the subject but were never read and state no anchor. It counts them as
`named but unread, no anchor`. All counts are in `manifest.json` under `dropped`.

**Two thresholds, on purpose.**
- The R7 gate (keep or drop a page) needs the name plus **one** anchor, as the brief says.
- To **verify** a fact for the subject, the page must name the subject in full and match **two** strong anchors with
  no contradiction (the two-anchor rule).

  A page that passes the gate with one anchor can add context. It cannot verify a fact on its own; it needs a T1
  source or an independent second source. This is the guard against wrong-person facts: any such fact caps the
  bench score at 4.

**Namesakes.**
- A page whose anchors contradict the subject (another date of birth, another state, federal custody when the
  subject is in state prison, a Canadian local paper with nothing linking it) is labelled `not-subject`.
- It is **sealed**:
  - its summary becomes "Rejected record from <domain> (details withheld; ref …)";
  - its identifiers are kept only as hashes;
  - its address becomes `sealed:<hash>`;
  - `sealed.jsonl` keeps only `{lead_id, ref, url hash, domain, reason}`.
- Possible namesakes (`namesake?`) and everything found under them are taken out of the case while the
  human-facing files are written. Namesakes are never listed.

### Second hop, role, evidence
- **Second hop** (`crimerecord.second_hop`):
  - the state DOC locator and the BOP check (two-anchor checked; the BOP namesake is sealed);
  - court documents by case number;
  - corroboration across independent domains.
- **Role (R3)**: from leads that are verified or identity-matched T1/T2 (never dark web):
  - an appellant caption ("X v. State") gives `convicted`;
  - a prosecution caption ("State v. X", "People v. X") gives `charged`;
  - an event stated as fact (plea, conviction, sentence) gives `convicted`; an arrest or charge gives `charged`;
  - a DOC number or custody facility learned from a matched page gives `convicted`.

  Otherwise the role is taken from `--role` (default `subject`) instead of refusing. An inferred role only moves
  `unknown`/`subject` upward and never overrides a role set by hand.
- **Evidence**: `evidence.core.discover` runs inside the budget: CourtListener, state courts, agency releases,
  official YouTube (`YOUTUBE_API_KEY`, else "YouTube skipped: no key"), Internet Archive and MuckRock. Then
  **records-request drafts** are written to `drafts/` for what was not found online. They are drafts only, never
  sent: Tabish approves and sends.

### Dark web (R6)
- It is off unless `LEADCHAIN_DARKWEB=1`.
- When on, every gate must pass:
  - the `robin-safe` service is defined in a compose file in the Robin folder (`docker-compose.robin-safe.yml`,
    next to Robin's own `docker-compose.yml`; the old shared name was the bug);
  - Docker answers;
  - the container's `--health` reports Tor SOCKS up and the local Qwen reachable;
  - `prove_isolation` passes;
  - no cloud key is set;
  - the subject is allow-listed.
- Any failure prints `dark web skipped: <reason>`, goes in the manifest, and the run carries on.
- Every dark-web lead is T4, needs-public-confirm, `found_by=robin`, and never counts as verified (nor for the role).

## 3. Redaction (R4)

- **Storage.** A protected person (victim, minor, relative, witness, private person) is stored as **hashes only**:
  `case.json` keeps `{name_hash, alias_hashes, role, redact_as}`, never the name. Names on the `--protect`
  command line and names learned from pages are hashed the same way.
- **One layer.** `store.safe_write` and `safe_append` pass every text file inside a case folder through
  `redaction.text`. That covers the dossier, briefs, CSVs, `case.json`, caches, tapes, `requests.log`, backups and
  manifests. `redaction.text`:
  1. never redacts the subject's own name (stale hashes of it are purged first);
  2. replaces protected names in the text;
  3. replaces protected-name slugs in URLs (`/shanann-watts-…` becomes `/redacted-…`).
- **Late names.** A name learned late in the run is applied to everything written earlier: `reredact_folder`
  rewrites every text file in the case folder (including gzip tape bodies) with the final list.
- **Final scan.** `final_scan` reads every file in the case folder: text, gzip and the PDF text layer. It also reads
  the Obsidian note. Any hit is **exit 3**. The hits are printed to the console only, never written.
- **What stays.** The raw, redacted page copies and the tape stay in `raw/`. They are the replay record and the
  proof of what was read. They are never published, and the final scan covers them too.

## 4. Determinism (R5)

Live and replay must give the same **verified set**: (fact key, normalised value) for every verified case fact, and
(type, canonical URL, summary) for every verified lead. These are the measures:

- **Order.** Producers are collected in a fixed order. Candidates are sorted with a total order. Analysis is
  serial. The memo is consumed in that order.
- **Time.** `run_date` is frozen in `case.json`, so "today" (ages, "where are they now") is the run's date. A phase
  cut is recorded in the tape as a `deadline` refusal, and the replay plan (`raw/tape/v2-plan.json`) records the
  pages analysed. The replay never consults its own clock.
- **Qwen.** Every answer is cached in `raw/tape/llm-cache.jsonl`, keyed by the hash of the redacted prompt. A rerun
  and a replay get the same answer. A replayed prompt that is not in the cache gets the heuristic answer; it never
  crashes and never makes a network call.
- **Bytes.** Every fetch, error and refusal is taped, and the live run parses the redacted bytes it taped (the PDF
  text layer for PDFs), exactly as the replay does.
- **No untaped tools.** Prospect runs skip the subprocess username scanners (maigret, sherlock), because their
  network traffic cannot be taped. The in-process platform checks still run.

`./lc replay <slug>` builds `cases/<slug>-replay/` from the tape and prints the parity. A difference is exit 5.

## 5. Outputs

| File | What |
|---|---|
| `dossier.md` / `dossier.pdf` | coverage line, verified facts with source link and tier, all verified case facts, timeline, where they are now, primary sources read, counts of namesakes/noise (never their details), skipped modules |
| `evidence.csv` | `kind, url, source_tier, licence_usage, title, status`: verified and identity-matched sources, then the evidence catalog |
| `scribe-brief.md` | crime: the writer's brief |
| `outreach-card.md`, `prospect.md` | sales prospect / client research |
| `record.md` | the record sheet (case facts table, custody, dockets) |
| `drafts/*.md` | records-request drafts (never sent) |
| `graph.html` | the lead graph, offline |
| `manifest.json` | counts, dropped noise, sealed namesakes, timings per phase, discovery per producer, skipped modules with reasons, coverage, redaction scan, exit code |
| `sealed.jsonl` | sealed namesakes: hash, domain, reason only |
| Obsidian note | in the vault, linked to the hub note `[[Tabish]]` |
| `raw/` | page copies, `requests.log`, `tape/`, `evidence-ledger.csv` (the internal page ledger; v1 called it evidence.csv) |

**Critical facts** (the coverage line, exit 2 below 50%):
- crime:
  - date of birth, arrest date, charges, case number, court, judge, prosecutor;
  - investigating agency, plea or verdict date, sentence, sentencing date, facility;
  - at least one primary source;
  - appeal or post-conviction status.
- prospects (counted only from pages actually read):
  - the company named on its own website, website reachable, location;
  - a public business contact, services, a decision maker named publicly;
  - reviews, public business socials, tech stack.

## 6. What is not done, and why

- **No live bench run from this container.** Its network policy blocks Wikipedia, CourtListener, the Wayback Machine
  and the press. The bench, `score_bench.py`, Qwen and Robin are on the Mac. The R1–R7 tests run offline on
  reconstructed pages: `tests/watts_sim.py` and `tests/fixtures/pages/`. Save real pages on the Mac with
  `tools/save_fixtures.py --case <slug> --bundle`.
- **Wikidata hints** (`seeds.wikidata`) are written but not wired into discovery yet. Wikidata is still used by the
  footprint and platform modules, from identity-matched articles only.
- **The R7 gate** applies to pages the v2 analysis reads. Items older modules add directly are cleaned by the noise
  pass after the second hop.
