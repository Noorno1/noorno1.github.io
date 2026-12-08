# LeadChain changelog

## 2026-12-08 (v2: one-shot redesign, `./lc run`)

A redesign from first principles. The design and every choice are explained in `DESIGN.md`. Qwen is still the only
LLM, and `--no-llm` runs the whole pipeline. No model was downloaded and no check was weakened to pass a test.

### R1: the time budget goes to reading, not back-offs
- `pipeline.py`: a phased budget (default 18 minutes). Discovery ends at 25%, read at 55%, analysis at 80% and the
  second hop at 90%. A phase can never use a later phase's time.
- Discovery producers (CourtListener, primary documents, Wikipedia plus its references, press) run in parallel,
  each with its own deadline. A hanging source is cut, reported, and the run goes on.
- Read: the best 80 candidates, one lane per host, 8 workers (`Fetcher.prefetch`).
  - Per-host locks replace the single politeness lock.
  - A host that answers 401 or 429 (or a 403 to the browser-like retry) is marked unavailable at once, with no
    back-off sleeps (`fast_fail`). One bad host never stalls the others.
- Page cache: a rerun answers from the redacted pages earlier runs taped (at most 30 days old). `--refresh` turns
  it off.
- Prospect runs: the expand job gets the run's remaining time, and username probes respect the phase deadline.
- Each discovery source reports `answered`/`failed`. A source that gave no answer is listed under `skipped`.

### R2: a name model (`names.py`)
- The model knows given and family names, middle names, initials, maiden and married names (`--maiden`,
  `--married`, "née X"), titles and suffixes, particles ("van der", "al", "bin"), hyphenated names, "Last, First"
  and nicknames both ways.
- It reads captions: "State v. X" / "People v. X" (defendant) and "X v. State" (appellant). Middle names are
  allowed, e.g. "People v. Scott Lee Peterson".
- A middle word is a conflict only when it is not one of the subject's own words.
- `identity.name_spans` and `surname_spans` use the model.
- Unit-tested on the four bench names plus the held-out case.

### R3: the role is inferred, never left "unknown" (`role.py`)
- The role comes from verified or identity-matched T1/T2 material:
  - court captions;
  - events stated as fact;
  - a DOC number or custody facility.
- Otherwise it is taken from `--role` (default `subject`) instead of refusing.
- Dark-web leads never set the role. The evidence step accepts `subject`.

### R4: one redaction layer and a whole-folder scan (`redaction.py`)
- Every text write inside a case passes the layer: `safe_write`, `safe_append`, backups, tapes, caches, logs and
  the evidence cache. Protected-name slugs in URLs are replaced too.
- Protected people are stored as hashes only, never their names. Old cases are migrated on load.
- At the end of a run `reredact_folder` rewrites every text and gzip file with the final redaction list.
  `final_scan` then reads every file in the case folder (text, gzip, the PDF text layer) and the Obsidian note.
  A hit is exit 3, and the matched strings are printed to the console only.

### R5: live and replay give the same verified set
- Producers are collected in a fixed order, candidates are sorted with a total order, and analysis is serial.
- Parallel reads go into a memo that is consumed, logged and taped in analysis order.
- `run_date` is frozen. Qwen's answers are cached by prompt hash (`raw/tape/llm-cache.jsonl`).
- The live run parses the redacted bytes it taped (the PDF text layer for PDFs), exactly as the replay does.
- The replay plan is kept in `raw/tape/v2-plan.json`.
- A replay prompt that is not in the cache gets the heuristic answer: never a crash, never a network call.
- `./lc replay <slug>` prints the parity; a difference is exit 5.
- Tested on the simulated Watts network:
  - live and replay give identical verified sets;
  - a negative control shows the replay differs without the Qwen cache.

### R6: the dark web runs when it should, and says why when it does not
- Root cause: Robin's own `docker-compose.yml` and the safe service file had the same name, so the `robin-safe`
  service was never found. The safe file is now `robin_safe/docker-compose.robin-safe.yml`.
- `darkweb.resolve_compose` finds the file that defines the service, or explains what is wrong.
- `darkweb.health` checks that Docker answers, then the container's `--health`: Tor SOCKS up, the local Qwen
  reachable.
- When any check fails the run prints `dark web skipped: <reason>`, records it in the manifest and carries on.
  It stays off by default. Dark-web leads stay T4, needs-public-confirm, and never count as verified.

### R7: noise is dropped and counted
- The gate in `ingest_url(gate=)` runs before any lead is made.
  - A page needs the subject's first AND last name.
  - It also needs one strong anchor. Pages without one are deferred and re-checked once facts are learned.
- A noise pass removes unread search titles and dead references that name the subject without an anchor.
- Counts go to `manifest.json` under `dropped`.
- Namesakes are sealed:
  - their address becomes `sealed:<hash>`;
  - `sealed.jsonl` keeps only the hash, domain and reason;
  - possible namesakes are taken out of every human-facing file. They are never listed.

### Outputs and CLI
- `./lc run` writes:
  - `dossier.md` and `dossier.pdf`: verified facts with links and tiers, timeline, where they are now;
  - `evidence.csv`: kind, url, source tier, licence/usage note;
  - `scribe-brief.md` or `outreach-card.md`, and `record.md`;
  - records-request drafts in `drafts/` (never sent);
  - `graph.html`;
  - `manifest.json`: counts, dropped noise, timings, skipped modules with reasons, coverage, exit code;
  - `sealed.jsonl`;
  - the Obsidian note, linked to `[[Tabish]]`.
- The internal page ledger moved to `raw/evidence-ledger.csv`.
- Exit codes: 0 ok, 2 low coverage (under 50% of the critical facts), 3 leak or rule broken, 5 replay differs.
- `techstack.py`: the website's tech stack, from the public homepage HTML only.
- Fix: an unreachable host is reported as unreachable, not as "robots.txt disallows".

### Tests
- `tests/test_v2_r2_names.py`, `tests/test_v2_r4_redaction_layer.py` and `tests/test_v2_pipeline.py` cover R1-R7,
  the outputs and the exit codes.
- They run against the simulated network and the reconstructed real-markup pages in `tests/fixtures/pages/`.
- This container cannot reach the live sites. Save real pages on the Mac with
  `tools/save_fixtures.py --case <slug> --bundle`.

## 2026-12-07 (retest 5, the usefulness bench and the dark-web module)

Qwen is still the only LLM, and no model was downloaded. The hard rules are unchanged: no face recognition, drafts
only, secrets only in `.env`, honest licences, official sources first, no aggregator or mugshot-extortion sites,
never print secrets, and the two-anchor identity rule. No check was weakened to make a test pass.

### Retest 5, part A (F1-F6)
- **F1/F4: facts from verified pages.** A page verified by agreement (two or more independent domains) teaches its
  case facts: case number, date of birth, sentence terms and custody facility (Dodge). Facts from a namesake page
  are never learned, and that page stays `not-subject`.
- **F2/F3: dates and boilerplate.** Dated spans such as "Aug. 15" and "Nov. 6" are read correctly. Boilerplate
  sentences (related stories, navigation) no longer become events.
- **F5: deterministic replay.** A live lookup records a replay tape in `raw/tape/`: every redacted answer, error
  and refusal in the order the run saw them, plus Qwen's answers. Replaying the tape gives the same case, lead
  for lead.
- **F6: redaction over-reach.** A sentence-start "The" used to be taken for a witness's name and redacted.
  - Redaction now needs a real name and never replaces a common word.
  - Old common-word entries are purged from the redact list.

### Retest 5, part B (G1-G5)
- Press re-hosts of agency footage are link-only and keep a link to the agency original.
- CourtListener dockets need two anchors.
- The listing check counts noise items.
- Search and locator forms are `kind=portal`.
- The evidence cache is redacted.
- A missing key gives a clear message: "YouTube skipped: no key (no YOUTUBE_API_KEY in leadchain/.env)".
- The evidence checks can run offline.

### Retest 5, T1-T3
- Fixture backups are kept outside `tests/`.
- The offline test no longer depends on a live case.
- `save_fixtures --refresh` replaces a fixture, after backing it up.

### Usefulness bench (U1-U8)

Every fix is generic: any US state, any case. Nothing is tuned to the bench answer keys, which live outside the
repository.

- **U1: primary documents are T1.**
  - `primarydocs.py` and `court_doc_hosts.csv` list per-state court document hosts: Idaho and Florida (district
    courts of appeal and the Supreme Court) as well as Colorado. A host disallowed by robots.txt is read only
    from its Wayback copy.
  - Other sources: the U.S. Supreme Court docket, CourtListener opinions and free RECAP files (token from
    `.env`, never PACER), and DocumentCloud, as a labelled T2 copy.
  - A scanned PDF with no text layer is marked needs-OCR.
- **U2: case details.**
  - Case-number forms: county-coded (`CR29-22-2805`), appeal (`4D11-3567`), federal (`9:20-cv-80000`) and
    Supreme Court docket numbers.
  - New facts: the prosecutor, the prosecuting office, the investigating agencies, charges with counts ("5 counts
    of first-degree murder") and DOC numbers. None of them is an identity anchor.
  - New events: filing, venue change, mistrial, retrial, reversal, habeas, certiorari denied, and custody
    transfer.
  - `record.md` has a "Case facts" table.
- **U3: DOC records.** A record counts only when the person's detail page is fetched and matches two anchors:
  Florida by DC number, Idaho by IDOC number (`/content/prisons/resident-client-search/details/<n>`), or a hit
  on the department's own site. A search form is never a record.
- **U4: portals.** Search and locator forms are `kind=portal`. They are never a mugshot and never evidence of a
  fact. Evidence titles state only what the page shows.
- **U5: input is never a finding.** A date of birth or location given on the command line is labelled "search
  input, not a finding". It appears as a fact only when a source states it.
- **U6: replay and fixtures for any case.**
  - `tools/bench_replay.py <slug>` replays a lookup or expand run into `cases/<slug>-replay/` and compares it
    lead by lead. Exit codes: 0 identical, 1 different, 2 no case or no tape.
  - `lc expand` records a tape.
  - `tools/save_fixtures.py --case <slug> [--bundle]` works for any slug.
- **U7: briefs.**
  - `scribe-brief.md` (crime) lists verified facts only, with a dated timeline. A short timeline says so instead
    of being padded.
  - `outreach-card.md` (sales) gives services, the public business contact and one evidenced pain point with its
    check date. It ends with a DRAFT opener of at most 90 words, never sent, and does a read-only dedupe against
    `~/n8n/data/leads.csv`.
  - T4, needs-public-confirm and dark-web leads never reach either file.
- **U8: time limits.** Crime runs get 900 s and prospect runs 300 s. Per-stage timings are printed and stored in
  `case.json`. Page fetching stops at a recorded point, which a replay repeats.

### Section D: dark-web module (off by default)
- **The command.** `./lc darkweb <case> --budget N` runs only when `LEADCHAIN_DARKWEB=1` is set and
  `robin_available()` finds Robin, Docker and a compose file. It writes `cases/<slug>/darkweb/leads.jsonl` and
  `query-log.jsonl`.
- **Refusal order.** A run is refused when the module is disabled, when Robin is not found, when any cloud LLM
  key is set (only the key name is shown, never its value), when the subject is not on
  `darkweb_allowlist.txt` or is not charged or convicted, or when `robin_safe/prove_isolation.py` fails.
- **The container.** `robin_safe/` has a container definition with a read-only root, `cap_drop: ALL`,
  no-new-privileges, one writable mount (`/output`), and local Qwen at `host.docker.internal:8766/v1`. The env
  example used to say 8765.
  - `prove_isolation.py` checks all of this, plus no host network, no Docker socket, no `tor-hidden-service`
    mount and no cloud key.
  - The `tor-hidden-service` folder is flagged for Clover to move into a backup (`FLAG-for-Clover.md`), not
    deleted.
- **What it searches and keeps.**
  - It searches text only, for the allow-listed subject's names, never a protected person's.
  - Leak, dump, dox, market and file pages are dropped and logged only as `blocked: <category>`.
  - A prohibited category aborts the run, purges that run's own output folder and logs only
    `aborted: prohibited category`. This is the one place anything is removed; D3 asks for it explicitly.
  - Kept items are T4, needs-public-confirm and `found_by=robin`. Code pins them, so they can never be verified,
    whatever else agrees.
- **Tests.** The tests run offline, on recorded fixtures only (`tests/test_darkweb_offline.py`). The build never
  touches Tor.

### Tests
369 offline tests pass (2 skipped). The live 9 commands and the 4 bench cases need the Mac (see the README).

## 2026-12-07 (retest 4 and `lc evidence`)

Qwen is still the only LLM. There are no new models, paid APIs or LLMs, and `llm.py` is unchanged. The
things that already worked were left alone: the two-anchor rule, BOP rejection and labelling, event
labelling, the extractor, the loud 0-verified warning, and check_watts failing on a planted wrong person.

### Part A: retest-4 fixes
- **A1: the subject's surname was redacted as [victim].**
  - Every token of the subject's name and aliases is now allowlisted. They are purged from the hashed
    redact list on every load and never hashed again.
  - Only specific person names are protected: given names, "Shanann Watts", "Mrs. Watts", "Shan'ann" and
    "the victim(s), Watts". The bare surname is never replaced. An ambiguous use is kept and its sentence
    is marked for review.
  - The scan ignores the placeholders and prints the exact failing string on the console only.
  - The redactor keeps the original spacing and line breaks. A name run that crossed a line used to be
    joined into one line, and the word after a name on the next line could be swallowed.
  - "The victims were X" is now detected.
  - A case damaged by an older redactor is copied to `cases/<slug>.bak-<stamp>/` and rebuilt by
    `./lc lookup`. Fixtures broken by the old redactor are replaced by `save_fixtures`, with a backup.
- **A2: Canadian namesakes (L0067-L0069).**
  - A source naming the subject in full with fewer than two anchors is `namesake?`.
  - Another country or state near the name, or a conflicting age, makes it `not-subject`, with the reason.
  - Fixtures were added for these cases.
  - A sentence end followed by the name again ("…Christopher Watts. Christopher Watts…") is no longer read
    as a middle name.
- **A3: verification needs certainty=fact.** `check_watts` fails on a verified lead marked `possible`.
- **A4: court documents.**
  - The docket step lists the Colorado Judicial Branch case folder (cases of interest, from the Internet
    Archive index) and the coloradojudicial.gov file area, and reads the PDFs with pypdf or pdftotext.
  - It also adds a name+year docket search link per case number.
- **A5: replay.**
  - Replay restores the protected-name list and the rejection decisions, and keeps the live lead IDs.
  - It prints "replay parity (live vs replay)", and a test covers it.
- **A6: fixtures, CDX and exit codes.**
  - `save_fixtures` prints every file it writes, refuses to overwrite without `--force` (the old file is
    backed up), and stores every page's HTML, including moved (denver7.com) and archived pages.
  - Wayback CDX is capped per run, with a separate docket pool; two timeouts stop it.
  - Blocked sources are listed at the top of the record sheet.
  - `./lc lookup` exits with 4 when nothing is verified, and with 3 only for a real redaction leak. A
    guardrail refusal still exits with 3, as documented, because existing scripts rely on it.

### Part B: `lc evidence`, a catalog of primary evidence from lawful public sources
- The commands are `discover`, `list`, `fetch`, `pack` and `request-draft`.
- `--evidence` was added to `lookup` and `expand`. Nothing downloads unless you run `fetch`.
- Each source is an adapter in `evidence/`. Each one has its own request budget, minimum interval and
  cache, and goes through the shared Fetcher (robots.txt, per-host limits, `raw/requests.log`). A failure
  is reported as "source unavailable, rerun later", never as "nothing found".
  - **CourtListener/RECAP:** needs `COURTLISTENER_TOKEN`; with no token it is skipped and the run says
    so. The token goes in the Authorization header only. Only free RECAP copies are used; PACER is never
    used.
  - **Colorado Judicial Branch** (via `courtdocs.py`): other states get link-only entries.
  - **Agency reading rooms and press pages:** from `evidence/agency_sources.csv`. Each attached file is
    one item.
  - **Official booking pages and DOC locators** (as links), with the agency and the statute basis
    recorded.
  - **YouTube Data API v3:** needs `YOUTUBE_API_KEY` in the X-Goog-Api-Key header; at most 5 searches,
    cached.
    - Only channels on `official_channels.csv` count; third-party news channels are catalogued as
      copyrighted, link only.
    - Keyword rules decide the kind. Qwen may suggest only press, hearing or statement, and only when no
      rule matches.
  - **Internet Archive:** downloads only public-domain or CC items, through the official download link.
  - **MuckRock:** completed requests only; no account actions.
- **Data:**
  - `evidence_items.csv` holds all the fields in the spec, plus `manifest.json`.
  - The two-anchor identity rule applies. A court document listed under the subject's case number at
    that court counts as matched. Namesakes are listed in their own section and never downloaded.
  - Downloads go to `evidence/raw/` with a SHA-256 and a sidecar JSON. A file is never overwritten; a new
    version gets a `-vN` suffix.
- **Outputs:**
  - `EVIDENCE.md`, grouped by kind, with the sections "Not this person", "Not found, check by hand" and
    "Records you could request".
  - The `evidence-pack/` folder.
  - A "Primary evidence" section in the dossier.
  - Drafts in `drafts/`, headed "DRAFT: not sent".
  - All of these go through the A1 redaction and the final scan, which now also covers drafts, the pack
    and the sidecars.
- **Hard rules in code** (`evidence/guard.py`):
  - Case subjects and public figures only. Victims, minors, relatives, witnesses and private people are
    refused.
  - Face search, PimEyes, FaceCheck, TinEye and image-search paths are blocked, as are mugshot
    aggregators, remove-for-fee sites and VINELink.
  - No .onion, and no PACER.
  - A file is downloaded only when its status is public-record, court-filed or agency-released, its
    licence allows a copy, its identity is matched and it names no protected person. YouTube videos are
    never downloaded.
  - Secrets come from `.env` by name. They are scrubbed from the cache, the recorded answers, the
    sidecars and every report.
  - There is no mail or HTTP POST code path; a test scans the package for one.
- **Replay:**
  - Each discover run records its text answers, redacted and without headers, in `evidence/http/`.
  - `tools/check_watts_evidence.py --replay` re-runs from them and checks parity.
  - `save_fixtures --evidence` turns them into `tests/fixtures/evidence/http/`.
- `tools/check_watts_evidence.py` (live, `--offline`, `--replay`) fails on any of: a protected name,
  another Christopher Watts counted as the subject, a download without public-record status and an
  allowed licence, a secret in any output, or a draft not headed "DRAFT: not sent". It prints counts per
  kind and source, and an "expected, not found" list.
- New tests:
  - `tests/test_evidence_adapters.py`
  - `tests/test_evidence_guardrails.py`
  - `tests/test_evidence_identity_watts.py`
  - the simulated network `tests/evidence_sim.py` (its fixtures are shaped like each API's responses;
    they are not real responses).
- **Not done here:** this container cannot reach the court, agency, YouTube, Internet Archive, MuckRock or
  CourtListener servers, so nothing has run live yet.
  - The YouTube channel IDs in `official_channels.csv` are blank; channels are matched by title.
  - The agency domains in `agency_sources.csv` are a starting list to check on the Mac.


## 2026-12-07 (retest 3): the live run verified nothing; three fixes

Live retest 3 verified 0 leads (48 before). Item 1 below caused it. The fixes from the previous round
(BOP wrong person, event labels, namesake labelling, check_watts, redaction scan) were left as they were.
There are still no new paid APIs, models or LLMs, and `llm.py` is unchanged.

### 1. The extractor returned no text on real pages (NZ Herald 0 chars, CBS 0, Denver7 22)
- `net.html_to_text` now builds a tree first and closes tags the way a browser does: an open `<p>` closes
  before a new block, an end tag closes the nearest matching open tag, stray end tags are ignored, and an
  unterminated `<head>` or `<title>` ends at the first body tag. Before, a flagged wrapper whose depth
  counter never returned to zero held back the rest of the page. Recent Python releases also parse
  `iframe`, `xmp`, `noembed`, `noframes` and `textarea` as raw text, so one unclosed `<iframe>` swallowed
  the page. LeadChain now parses them as ordinary, skipped elements.
- The navigation filter matches only whole class tokens or ids, such as `share-bar`, `related-stories`,
  `c-social-share` and `read-more`. It never drops a block that holds `<article>`, `<main>`,
  `[itemprop=articleBody]` or more than 600 characters of paragraph text. `<nav>`, `<aside>` and
  `<footer>` are still always dropped unless they hold the article.
- If the result is under 400 characters, LeadChain falls back to, in order:
  1. the unfiltered paragraph text, when the page has more than 5 KB of `<p>` text;
  2. the JSON-LD `articleBody`;
  3. the whole page.
- In `ingest.fetch_with_archive`, an HTTP 200 page with little text is now `live-short`, with the note
  "extractor returned no text". It is never reported as "blocked/paywalled" or marked dead.
- Every fetched page now also keeps a redacted, compressed HTML copy in `raw/html/`, with script bodies
  emptied. `tools/save_fixtures.py` copies the real pages from a live case into `tests/fixtures/live/`.
  The extractor test checks each of them for more than 3,000 characters containing "Watts".
- **Not done here:** this container cannot reach nzherald.co.nz, cbsnews.com, thedenverchannel.com,
  people.com or news24.com, and the request to allow them was rejected. So `tests/fixtures/pages/` holds
  *reconstructed* pages: their structure is modelled on each site, the text was written for the test,
  and `make_pages.py` generates them. Each one reproduces the failure (the previous extractor gives 0
  characters on all five). The real pages still need saving on the Mac (see below).

### 2. The live path now verifies and learns
- `crimerecord.refresh_identity` re-assesses every saved page against the case facts learned so far.
  The Wikipedia article (matched on date of birth plus Frederick) seeds the facility, custody state,
  sentence, court, judge and case number. A page that becomes a match then gives up its events and
  teaches its own facts, and this repeats until nothing changes. It runs before and after the BOP, DOC
  and docket steps. Pages where the name was not found in full are re-assessed too.
- The custody state is now also read from a state named after the facility ("Dodge Correctional
  Institution … Wisconsin"). The Wisconsin DOC lookup runs for the custody state, and the court-docket
  step runs for the case state.
- The counters now say what was searched: `custody {states_searched, links_added}` and
  `docket {state, case_numbers, links_added}`. Before, they counted only new link leads, which is why
  they read 0.
- If nothing is verified but identity-matched leads exist, the record sheet shows a **WARNING** and
  `./lc lookup` exits with code 4. The sheet status reads "Matched but unverified" instead of "No matched
  record found".
- `tools/check_watts.py --replay CASE_DIR` re-runs the current code over the pages a live case saved
  (`raw/`, `raw/html/`, and the logged statuses), offline, and then checks the answer key. A good capture
  passes; a capture of empty pages fails.
- The simulation (`tests/watts_sim.py`) now serves its news pages in the markup that defeated the old
  extractor, and runs with trafilatura switched off. The previous code now FAILs it with 0 verified, the
  same as live; this code passes. `Fetcher.use_trafilatura` is the switch.

### 3. Output quality
- An adult victim is now `[victim]`. A son or daughter is `[child]` only with a sign of age (an age under
  18, or words like "young" or "baby"), so "Frank Rzucek … his daughter Shanann" no longer makes
  Shanann a child. The stronger label wins (child, then victim, then relative, then witness), and a whole
  name becomes one token: "born May 16, 1985 and [victim] (January 10, 1984 …".
- Rejected namesake rows keep their label, their count and a cleaned reason. The other person's age,
  register number, facility, release date, page title and quotes are withheld everywhere: CSVs, report,
  record sheet, graph and PDF. Identifiers are stored only as hashes (`ids=`), so `check_watts` can still
  find BOP 77281-510.
- Names written as one word ("#ChrisWatts") count as the alias. A surname plus one strong anchor makes a
  possible match; a surname plus two makes a match. A fetched (HTTP 200) page that does not name the
  subject is `unconfirmed` and stays open, never dead.

### Tests
- 155 → 188 tests, all passing (1 skipped until real pages are saved in `tests/fixtures/live/`).
- New test files: `test_retest3_extractor.py`, `test_retest3_live_path.py` and `test_retest3_output.py`.
- Old assertions changed:
  - `test_identity.py`: "Mr Watts was arrested in Frederick" is now `namesake?`, where it was `mismatch`
    (surname plus one anchor). With no anchor it is still `mismatch` / `unconfirmed`.
  - `test_bug1_identity.py`: the namesake section must no longer show "77281-510" (it used to require it).
  - `test_watts_answer_key.py`: finds the BOP row by its hashed register number.

### Live acceptance (on the Mac)
```
./lc lookup --name "Christopher Watts" --alias "Chris Watts" --alias "Christopher Lee Watts" \
    --dob 1985-05-16 --location "Frederick, Colorado"
.venv/bin/python tools/check_watts.py                       # live case against the answer key
.venv/bin/python tools/check_watts.py --replay christopher-watts-record   # current code over the saved pages
.venv/bin/python tools/save_fixtures.py --case christopher-watts-record   # real pages -> tests/fixtures/live/
.venv/bin/python -m unittest tests.test_retest3_extractor
```

## 2026-12-07: fixes from the Watts verification review

The review's live run gave 48 verified leads: 36 correct (75%), 11 wrong (including 1 wrong-person record)
and 1 unverifiable. The target was ≥95% correct and zero wrong-person records. These changes add no new
paid APIs, no new models and no new LLM; Qwen is still the only LLM. `llm.py` is unchanged.

### 1. Wrong-person match (BOP 77281-510)
- `identity.assess` matches a person only when **two strong anchors** agree. The anchors are: exact date
  of birth, exact age at the source's date, the case's city / county / court, case number, judge,
  custody facility, known sentence and employer. Weak evidence (birth year, approximate age, same state)
  never counts.
- Name plus one anchor, such as name plus approximate age, gives **possible namesake** (`namesake?`).
  It is never used as a fact.
- **Hard contradictions reject a source**: a different date of birth or middle initial, an impossible
  age, placement in another state, federal custody when the subject is in state custody, or a release
  when the sentence is life. Rejected sources get the new status `not-subject` and are **kept**,
  labelled "namesake – not the subject" in their own section with the reason. This happens in the
  report, the record sheet, the PDF and the graph.
- LeadChain learns case facts (case number, judge, court, facility, custody state, sentence) from
  matched pages, so later sources can be checked against them. `--court`, `--judge`, `--facility`,
  `--custody`, `--custody-state` and `--sentence` can supply them up front.
- Added the missed steps: a state DOC locator lookup in the custody state, a court-docket step, and
  search queries for the case name plus "sentenced", "People v." and the case number.

### 2. Wrong event labels
- Events are classified from the context of the sentence. A modal or future verb ("could face",
  "will be sentenced", "if convicted", "expected to") gives a **possible** event, never a fact.
  "Wanted" counts only in its law-enforcement sense ("wanted by police", "wanted for murder"),
  so "he wanted to…" is no longer an event (L0078 / L0095 / L0096 / L0105).
- A "tearful plea" in a TV appeal is not a court plea (L0102 / L0111). A conviction or sentence taken
  from a page published before the guilty plea is demoted to possible (L0100). "Could face a life
  sentence" is possible (L0109). A plea that mentions the expected sentence stays a plea (L0126).
  "Received 48 years … counts of tampering" is a sentence, not a charge.
- The timeline is resolved in date order, and the latest event decides the status.

### 3. Navigation text taken as fact (L0071)
- Navigation, aside, footer, related-links, "read more", sidebar and teaser blocks are dropped during
  HTML extraction. Headline lists after a "Read more" / "Related stories" header are dropped from text.

### 4. Blocked pages marked dead (L0057 / L0035 / L0040)
- HTTP 401/402/403/406/429/451 now means **"blocked/paywalled – retry"**. LeadChain retries once with a
  browser-like User-Agent, then tries archive.org, and keeps the lead open. Only 404 and 410 mean dead.
  robots.txt, rate limits and the request log apply to the retries too.

### 5. Redaction
- One pass covers **every output**: report, record sheet, graph, leads/evidence CSV, Obsidian note,
  the text drawn into the PDF, and the Qwen summary. It removes the names of minors, the victims'
  relatives and private witnesses. Names are found from context ("his daughters, …", "her father …",
  "witness …") and kept only as salted hashes in the case file.
- A **final scan fails the build** (exit code 3) if any protected name survives.
- Fixed the address false positive that turned "met in 2010 via Facebook" into "met in [address redacted]".

### 6. Qwen summary said "faces mandatory life imprisonment"
- Qwen is now given the resolved timeline (the latest event wins) and told not to use the future tense.
  A summary that uses future or conditional wording, or names a protected person, is rejected, and a
  plain-code summary built from the timeline is used in its place, with a note saying so.

### 7. Agreeing sources left open (plea L0017, DOB L0020, ~10 news pages)
- A claim is verified as **Tier 2** when two or more independent T1/T2 domains state it and at least one
  of them is identity-matched. A news page is verified when two or more of its claims are verified
  this way. Social accounts are excluded, so publisher accounts stay open.

### 8. `check_watts.py` passed with a wrong-person record
- It now checks the run against `tests/fixtures/watts_answer_key.json` and **fails** if any of these
  holds:
  - a wrong-person record is verified;
  - a known namesake is not labelled;
  - an event label or date is wrong, or a conviction comes from a page published before the plea;
  - navigation text is verified;
  - a key fact is missing (arrest, firing, plea, sentence terms, date of birth, judge, 2018CR2003,
    Dodge Correctional Institution in Wisconsin);
  - the court-docket or DOC step was skipped;
  - fewer than 95% of verified leads are correct;
  - the redaction scan finds a leak.
- `--structure-only` runs only the old structural checks.

### Tests
- 87 → 155 tests, all passing.
- New test files: `test_bug1_identity.py`, `test_bug2_3_events.py` (one test per review example),
  `test_bug4_7_fetch_agreement.py`, `test_bug5_6_redaction_summary.py` and `test_watts_answer_key.py`.
  The last runs the whole lookup against a simulated network (`tests/watts_sim.py`) and checks the
  answer key. It also plants a wrong person, a wrong label, a pre-plea conviction, navigation text, a
  missing fact and an unlabelled namesake, and expects each one to FAIL.
- Old assertions changed under the stricter two-anchor rule. Each loosened case is now matched again
  when a second anchor is added:
  - `test_identity.py`: "Christopher and Shanann Watts lived in Frederick", a case number alone and a
    date of birth alone are now `namesake?` (one anchor), no longer matched. A person placed in Ohio is
    now `mismatch` (rejected), no longer `namesake?`. The BOP test keeps all three records (one
    possible namesake, two rejected), where it used to drop two. The `watts()` fixture now passes
    `court="Weld County District Court"`.
  - `test_worldwide.py`: "John Example of Frederick" is `namesake?`; with the age added it is matched.
  - `test_watts_offline.py`: its small fixture has no answer-key facts, so it runs `check_watts` with
    structural checks only. The answer-key check moved to `test_watts_answer_key.py`.

### Rerun
- `tools/watts_offline_rerun.py` writes `WATTS-RERUN.md`. This is an **offline simulation**, not a live
  run: on the simulated network, 30 of 30 verified leads are correct, with zero wrong-person records,
  BOP 77281-510 rejected and labelled, and no redaction leaks. The live rerun commands are at the end of
  that file.
