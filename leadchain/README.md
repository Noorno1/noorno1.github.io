# LeadChain

LeadChain is a local research tool for public digital footprints. It serves three kinds of work:

- true-crime case research (full footprints for charged or convicted subjects, officials and public figures only);
- criminal-record lookups: type a name and get every public record event, with its photos and proof;
- business-identity research for sales and clients.

It works worldwide: 42 countries have their own court, company-register, news and Wikipedia sources built in.

Every finding is a **lead** in a chain. A lead records:

- its parents (what it came from) and its children (what it points to);
- its source and source tier;
- its verification status;
- the raw page text it came from, with a SHA-256 hash and a timestamp.

Leads are stored in `cases/<slug>/`.

```
cases/<slug>/
  case.json        subject, profile, country, people and their roles (victim/relative/minor/... = protected)
  leads.csv        lead_id, parent_ids, case, type, summary, source_url, source_tier, status,
                   confidence, found_by, depth, created_at, notes
  evidence.csv     which fetched source backs which lead (url, tier, kind, raw file, sha256)
  raw/             redacted page text (*.txt, with original + stored SHA-256 and fetch time)
  raw/requests.log every request: allowed, refused by robots.txt or by a guardrail
  media/           photos saved from record pages, named by their hash
  jobs/            one JSON per run; status is "finished" only if every step succeeded
  record.md        criminal-record sheet (crime cases after `lookup` or `record`)
  report.md        timeline, verified chains, open leads, dead ends, needs-public-confirm, media + licences,
                   and a channel-safe section (verified T1/T2 only)
  dossier.pdf      the case file: everything above in one PDF, with every source and hash
  prospect.md      sales profile only
  graph.html       self-contained offline graph, with a "Download case file (PDF)" button
```

## Quick start: double-click

1. Download the project and unzip it.
2. Double-click **LeadChain.command**. The first time, macOS may ask: right-click it, choose **Open**, then **Open** again.
3. Type the person's full name, and if you know them, their date of birth and city. A date of birth or age is what rules out other people with the same name.
4. When the search finishes, the case file PDF and the graph open by themselves. They are saved in `~/HermesOps/crime-research/leadchain/cases/<name>-record/`.

The first run installs LeadChain into `~/HermesOps/crime-research/leadchain` (backing up anything it would replace). Until `config.toml` points at your local LLM, the launcher runs without it.

## Setup (Mac Studio)

1. Copy the project in place. `install.sh` backs up every file it would overwrite as `name.bak-YYYYMMDD-HHMM`. It never deletes anything.
   ```sh
   ./install.sh                     # installs to ~/HermesOps/crime-research/leadchain
   cd ~/HermesOps/crime-research/leadchain
   ```
   The installer creates `.venv` with `/opt/homebrew/bin/python3` and installs `requirements.txt`: `maigret`, `sherlock-project`, `trafilatura`, `Pillow` and `reportlab`. No model is downloaded.
2. Point LeadChain at your local LLM. The default is the local Qwen at `http://127.0.0.1:8766/v1` (OpenAI-compatible):
   ```sh
   cp config.toml.example config.toml   # edit [llm] base_url and model if yours differ
   ```
   - Reasoning models are supported. A reply with `content: null` falls back to `reasoning_content`. `<think>` blocks are stripped. An empty reply fails cleanly instead of crashing.
   - `max_tokens` defaults to 600. `chat_template_kwargs: {"enable_thinking": false}` is sent, and dropped automatically if the server rejects it.
   - Before the first request, `tools/wait_for_qwen.py` waits up to 10 minutes for the server, then fails loudly (exit 4).
   - `--no-llm` never contacts the server.

   Environment variables override the file. They are:
   - `LEADCHAIN_LLM_URL`, `LEADCHAIN_LLM_MODEL`, `LEADCHAIN_LLM_MAX_TOKENS`, `LEADCHAIN_LLM_WAIT_SCRIPT`;
   - `LEADCHAIN_CASES`, `LEADCHAIN_OBSIDIAN`, `LEADCHAIN_OBSIDIAN_HUB`, `LEADCHAIN_HERMES_QUEUE`;
   - `LEADCHAIN_MAX_HANDLES`, `LEADCHAIN_HANDLE_SECONDS`;
   - `COURTLISTENER_TOKEN`, `YOUTUBE_API_KEY`, `OPENCORPORATES_TOKEN` and `COMPANIES_HOUSE_KEY` (free, optional API keys).

   Put the keys in `leadchain/.env` (git-ignored), one `NAME=value` per line, and run `chmod 600 .env`.
   LeadChain reads each key by name and warns if the file can be read by others. It never prints, logs or
   stores a key: keys go in request headers only, and every output is scrubbed of token-like strings.
3. Run the tests. They need no network access:
   ```sh
   .venv/bin/python -m unittest discover -s tests -v
   ```

## Commands

Run every command through `./lc`, which uses the venv.

| Command | What it does |
|---|---|
| `./lc lookup --name N [--dob] [--age-range] [--location] [--country] [--alias] [--case-number] [--footprint] [--vault DIR]` | One step: searches public records for the name and writes record.md, report.md, dossier.pdf and graph.html |
| `./lc new-case --name N --profile crime\|sales-prospect\|client-research [--case-name] [--alias] [--username] [--dob] [--age-range] [--location] [--country] [--employer] [--role] [--company] [--domain]` | Creates the case and its root lead |
| `./lc add-person CASE --name N --role victim\|minor\|relative\|witness\|convicted\|charged\|official\|public-figure` | Records a person's role. Protected roles never get a footprint. The names of minors and relatives are redacted everywhere. |
| `./lc add CASE --type T --summary S [--parent L0001] [--url U]` | Adds a lead by hand |
| `./lc link CASE PARENT CHILD` | Links two leads |
| `./lc set-status CASE L0007 verified\|dead\|open\|needs-public-confirm` | Changes a lead's status. Setting `verified` without qualifying evidence is refused. |
| `./lc set-role CASE charged\|convicted\|...` | Changes the subject's role, for example after checking record.md |
| `./lc expand CASE [--depth 4] [--budget 60] [--no-llm] [--no-usernames] [--max-handles 3] [--handle-seconds 90]` | Seeds the footprint, records and media modules, then follows open leads, T1 first. leads.csv and evidence.csv are saved after every new lead |
| `./lc seed-pack PACK_DIR [--case SLUG]` | Imports a crime research pack's sources (markdown links, bare URLs, CSV `url` columns) as leads; `expand` fetches them |
| `./lc queue-job CASE [--depth 3] [--budget 80] [--no-llm] [--out DIR]` | Writes a Hermes queue `.job` that waits for Qwen, runs `expand` with caps, then `report` (see BRIEF-leadchain.md) |
| `./lc footprint CASE [--person N]` | Runs the footprint module on its own |
| `./lc records CASE` | Runs the records module on its own |
| `./lc record CASE` | Runs the criminal-record search for an existing crime case and writes record.md |
| `./lc media CASE [--historic]` | Runs the media module on its own |
| `./lc image CASE --photo P \| --url U` | Image provenance: EXIF, hashes and reverse-search links |
| `./lc report CASE [--no-obsidian] [--no-pdf] [--vault DIR]` | Writes report.md, dossier.pdf, graph.html, prospect.md (sales only) and the Obsidian note |
| `./lc dossier CASE [--out ~/Downloads/file.pdf]` | Writes the case file PDF only, and optionally copies it somewhere |
| `./lc graph CASE` | Writes graph.html only |
| `./lc evidence discover CASE [--sources all\|courtlistener,statecourt,agency,mugshot,youtube,archive,muckrock] [--budget 40]` | Catalogs primary evidence from lawful public sources and writes EVIDENCE.md, evidence_items.csv and manifest.json. Nothing is downloaded |
| `./lc evidence list CASE [--kind bodycam] [--status agency-released\|matched\|fetched]` | Lists the catalogued items |
| `./lc evidence fetch CASE E0003 [E0004 ...]` | Downloads items that are public records with a licence that allows a copy, into `evidence/raw/` with a SHA-256 and a sidecar JSON |
| `./lc evidence pack CASE` | Writes `evidence-pack/`: the downloaded files, manifest.json, evidence_items.csv and EVIDENCE.md |
| `./lc evidence request-draft CASE "Agency" --items E0001 [--fee-cap 25]` | Writes a records-request draft to `drafts/`, headed "DRAFT: not sent". You review it and send it yourself |
| `./lc lookup ... --evidence` / `./lc expand CASE --evidence` | Runs `evidence discover` after the lookup or expand |
| `./lc darkweb CASE [--budget 4]` | Dark-web text leads through the isolated robin-safe container. **Off by default**: needs `LEADCHAIN_DARKWEB=1`, Robin plus Docker, a subject on `darkweb_allowlist.txt`, no cloud LLM key, and a passing `robin_safe/prove_isolation.py`. Leads are always T4 and needs-public-confirm |
| `./lc platforms` | Lists every platform and country covered |
| `./lc list` | Lists cases |

Exit codes:

- `0`: ok
- `2`: usage error
- `3`: refused by a guardrail, or a protected name survived in an output (the redaction scan prints the exact string)
- `4`: the LLM was unavailable (the job is marked `failed`), or `./lc lookup` verified nothing
- `5`: the run failed, for example because no source was reachable; the job is marked `failed`

## Examples

```sh
# Criminal-record lookup: a name in, a record sheet and a case file out.
# Give a date of birth or age range and a location, so namesakes can be ruled out.
./lc lookup --name "Christopher Watts" --dob 1985-05-16 --location "Frederick, Colorado"
open cases/christopher-watts-record/dossier.pdf

# Crime: the convicted subject only. Victims and relatives are recorded as protected first.
./lc new-case --name "Christopher Watts" --alias "Chris Watts" --profile crime \
   --case-name "Watts family murders" --role convicted --location "Frederick, Colorado" --slug watts-family-murders
./lc add-person watts-family-murders --name "Bella Watts" --role minor
./lc add-person watts-family-murders --name "Sandi Rzucek" --role relative
./lc expand watts-family-murders --depth 4 --budget 120
./lc report watts-family-murders
open cases/watts-family-murders/graph.html      # "Download case file (PDF)" is in the graph's tools

# Sales: business identity only
./lc new-case --name "Kim Thompson" --profile sales-prospect --company "RAW Coffee Company" \
   --domain rawcoffeecompany.com --location "Al Quoz, Dubai, UAE" --slug raw-coffee-company
./lc expand raw-coffee-company --depth 3 --budget 40
./lc report raw-coffee-company        # -> cases/raw-coffee-company/prospect.md and dossier.pdf

# A refused footprint (exit 3)
./lc footprint watts-family-murders --person "Sandi Rzucek"

# All acceptance tests. Output goes to the screen and to acceptance-output-<stamp>.txt.
./run_acceptance.sh                   # add --no-llm to use heuristics instead of the local LLM
```

## The case file (dossier.pdf)

`./lc report`, `./lc lookup` and `./lc dossier` write `cases/<slug>/dossier.pdf`. The graph's **Download case file (PDF)** button saves it as `<slug>-case-file.pdf`. It is built by plain code from the case folder, and holds:

1. **Cover.** A research-folder cover marked *Confidential*, with the subject, file number, dates, record status, tallies, and a photo when a matched official or news photo exists. Aggregator photos never go on the cover.
2. **Contents** and a key to tiers and statuses.
3. **Subject and summary:** identifiers, leads by status, sources by tier, protected people (labels only) and the key findings.
4. **Criminal record** (crime cases): status, an events table (when, what, where, sources), the sources' own words, photos with rights notes, mugshot-aggregator listings marked *Do not publish*, and possible namesakes.
5. **Verified facts and timeline:** the dated timeline, channel-safe facts (T1/T2), facts verified by two open sources, and documents.
6. **Digital footprint:** accounts, posts and mentions with their status, or the reason no footprint was collected.
7. People, organisations and places; media and licences; lead chains; open leads; leads needing public confirmation; dead ends; portals to check by hand; and the method and limits.
8. **Appendices:** every saved source with its full SHA-256 and fetch time, the request-log summary, and the full lead register.

Every link in the PDF is clickable, and lead IDs match leads.csv and the graph. On a Mac it uses Charter, Avenir Next and Menlo, falling back to Georgia/Arial, then Liberation or DejaVu, with Arial Unicode for other scripts.

## Modules

- **footprint.py**: username and web discovery.
  - **platforms.py** covers 60 named platforms. 21 are checked through public APIs or public pages, including GitHub, GitLab, Codeberg, Keybase, Mastodon (10 instances), Bluesky, Hacker News, DEV, Medium, Substack, Linktree, Gravatar, Chess.com, Lichess, Steam, Docker Hub, npm, PyPI, Reddit, Telegram and YouTube. It also searches by name in ORCID, OpenAlex, Apple Podcasts, GitHub, Bluesky and Hacker News. Wikidata account properties become strong signals. Login-walled networks (Instagram, Facebook, LinkedIn, TikTok and others) are recorded only from public cross-links.
  - Username databases run through LeadChain's own fetcher, so robots.txt, rate limits and the request log all apply: WhatsMyName (~690 sites), Sherlock (~470 sites) and Maigret (3,000+ sites, pre-filtered by robots.txt and the guardrails).
  - It searches the web and news in the subject's country and language (DuckDuckGo region, GDELT source country with a date window), Wikipedia in English and the local language (cited references become leads), and the Wayback Machine.
  - Usernames: at most 3 handles (`--max-handles`), about 90 s each across all checkers (`--handle-seconds`). Supplied handles come first, then handles a matched source links to the subject. For very common names (for example Christopher Watts), handles guessed from the name are skipped.
  - A username match stays unverified until a second signal confirms it: a cross-link between profiles, a Wikidata identifier, matching bio details, or the same profile-image dHash.
- **records.py**: worldwide official sources.
  - Worldwide: Interpol red notices, UN Security Council sanctions, GLEIF (company identifiers).
  - United States: CourtListener, DOJ press releases, the FBI public API, and the Bureau of Prisons inmate locator.
  - United Kingdom: Find Case Law (National Archives).
  - Company registers: OpenCorporates and Companies House (with a free key), and France and Norway (open APIs).
  - **intl.py**: for 42 countries, court and company-register portals that forbid automation are listed as "check by hand" links.
- **identity.py**: is a source about this person or a namesake?
  - **Matched** means the source has the full name plus **two strong anchors** that agree. Anchors are: an exact date of birth (any common format); an exact age at the source's date; the case's city, county or court; a case number (`2018CR2003` and `18CR2003` are the same); the judge; the custody facility; the known sentence; the employer. A birth year, an approximate age (±1) or the same state alone are weak and never count.
  - **One anchor or none** gives `namesake?` (possible namesake). These sources are never verified, even from a T1 source, and are listed under "Possible namesakes (not this person)".
  - **A contradiction rejects the source**: another date of birth or middle initial, an impossible age, placement in another state, federal custody (BOP) when the subject is in state prison, or a release when the sentence is life. Rejected sources get the status `not-subject`. They are kept, and listed under "Namesakes – not the subject (rejected)" with the reason.
  - Case facts (case number, judge, court, facility, custody state, sentence) are learned from matched pages. They can also be given up front with `--court`, `--judge`, `--facility`, `--custody state|federal|county`, `--custody-state WI` and `--sentence` on `new-case` and `lookup`.
- **discover.py**: discovery for known cases that does not depend on a search engine.
  - **Wikipedia.** Articles are found by title (robots.txt blocks the search API), including the case name, with disambiguation pages followed. An article is kept only when it is identity-matched. Its cited references are fetched, and its Wikidata item is taken from the matched article only.
  - **News when DuckDuckGo answers with its 202 bot challenge.** GDELT (from 2017), Google News RSS for name plus location, and the Wayback CDX index of national and in-state news sites.
  - **US states.** Department of corrections, state courts and VINELink, as check-by-hand links.
  - **Custody and docket.** A state DOC locator lookup in the custody state and a court-docket step must both run before a case is called complete.
  - **Blocked is not dead.** HTTP 401/402/403/406/429/451 is "blocked/paywalled – retry": one retry with a browser-like User-Agent, then archive.org, and the lead stays open. Only 404 and 410 mean `dead`.
  - **Rate limits.** Rate-limited sources (429, 403 or 202 from known hosts) back off exponentially and honour `Retry-After`. A source that keeps refusing is skipped for the run and listed as "Sources unavailable during this run".
- **crimerecord.py**: the criminal-record lookup. It starts from the identity-matched Wikipedia article and its sources, and uses identity.py for every page.
  - It searches court and government sites, then news, for the name with record words (arrested, charged, convicted, sentenced, mugshot, booking), in the subject's country.
  - Each sentence becomes an event (arrest, charge, plea, trial, conviction, sentence, acquittal, wanted), with what, where and when.
  - Juvenile records are refused: a subject under 18 gets no record search.
  - **Photos** are saved with a rights note: US federal photos are public domain, other government photos need the agency's terms, news photos are the publisher's copyright, and anything unclear is marked *do not publish*. Arrest photos of people not convicted carry a presumed-innocent warning.
  - **Mugshot aggregators** (mugshots.com, bustednewspaper.com, arrests.org, jailbase.com and others) are fetched only after official and news sources. Their listings are T4: always needs-public-confirm, never verified, never channel-safe, and their photos are marked *DO NOT PUBLISH*. Each listing gets a "confirm with the booking agency" lead. Paid record resellers and sex-offender registries stay blocked.
- **media.py**: GDELT, Chronicling America, Internet Archive and Wikimedia Commons. Every media lead records its licence. Items without a clear licence are marked "do not publish".
- **image_provenance.py**:
  - EXIF data. GPS and serial numbers are reported only as "present" and are never stored.
  - SHA-256, aHash, dHash and pHash.
  - TinEye, Bing Visual Search and Google Lens links.
  - There is no face recognition.
- **expand.py**: a job runner with a depth cap and a budget.
  - Before any work it checks that the LLM is usable.
  - The LLM is used only for relevance and summaries. Fact sentences are extracted by plain code; trafilatura isolates each article's main text.
  - Corroboration is plain string matching across stored raw pages.
  - If the LLM returns 503 "Loading", it polls with backoff for up to 10 minutes and then fails loudly. The job is marked `failed` and never `finished`.
- **graph.py**: an offline "light table" view.
  - Colour shows status and shape shows tier (T1 square, T2 diamond, T3 dot, T4 triangle).
  - Selecting a lead lights up its chain of custody back to the case root and dims the rest. The side panel shows the lead text, its source and saved copies, the chain, and the leads that follow from it.
  - You can search and filter by status, and the footprint is collapsed into a cluster.
  - "Download case file (PDF)" saves dossier.pdf.
  - The page works on a phone.
- **dossier.py**: the case file PDF (see above).
- **report.py**: writes report.md and prospect.md.
- **obsidian.py**: writes `<vault>/<Case> — <kind> (LeadChain).md`, which links to the report, the case file and the graph.
  - The vault comes from `--vault`, `[paths] obsidian_dir` or `LEADCHAIN_OBSIDIAN` (default `~/Obsidian/fts-ops`).
  - Every case note links to the hub note `[[Tabish]]` (`[obsidian] hub`). The hub lists every case once, and is backed up before a line is appended.
- **seed_pack.py**, **hermes.py**: the `seed-pack` and `queue-job` commands. See **BRIEF-leadchain.md** for queue agents.
- **primarydocs.py** with **court_doc_hosts.csv**: primary court documents (T1), found for each state.
  - Court document hosts by state. A host that robots.txt disallows is read only from its Wayback copy.
  - The U.S. Supreme Court docket.
  - CourtListener opinions and free RECAP files (`COURTLISTENER_TOKEN`, never PACER).
  - DocumentCloud, as a labelled T2 copy.
  - Scanned PDFs are marked needs-OCR.
  - To add a state, add rows to the CSV.
- **briefs.py**: `scribe-brief.md` (crime) and `outreach-card.md` (sales), written by `lookup` and `report`.
  - Both use verified, non-T4 material only.
  - The outreach opener is a DRAFT of at most 90 words, and nothing is sent.
  - Dedupe against `~/n8n/data/leads.csv` is read-only.
- **timing.py**: per-stage timings, printed as `[time] …` and kept in `case.json`.
  - Crime runs have a 900 s limit and prospect runs 300 s. Page fetching stops at a recorded point.
- **robin_hook.py** and **darkweb.py**: the dark-web module, which is off by default (see "Dark-web module" below).
  LeadChain's own fetcher still refuses every `.onion` host.

## Tiers (worldwide)

- **T1**: court or government records in any country (`.gov`, `.gov.xx`, `.gob.xx`, `.gouv.fr`, `.go.jp`, `.police.uk`, …), international bodies (Interpol, UN, Europol, ECHR, ICC), legal information institutes (BAILII, CanLII, AustLII, Indian Kanoon, …) and company registers.
- **T2**: wire services and established national news worldwide (about 200 outlets).
- **T3**: everything else, including Wikipedia, company sites and social profiles.
- **T4**: forums, mugshot aggregators and the dark web.

## Guardrails (enforced in code: guardrails.py, store.py, net.py)

- **Public data only.** These are blocked:
  - logins, password-reset and account-recovery paths;
  - people-search and data-broker sites, and paid record resellers;
  - breach and leak databases;
  - face-search services;
  - sex-offender registries;
  - `.onion` and `.i2p` hosts.

  Holehe-style modules and face-recognition libraries are refused at startup.
- **Redaction.** Before anything is stored, in raw files and in leads, LeadChain redacts:
  - personal phone numbers, personal emails, street addresses, villa or flat numbers and GPS coordinates, in US, UK, European, Gulf and South Asian formats;
  - free-mail addresses from providers worldwide.

  Names of minors and relatives are replaced with labels, with or without accents.
- **Sales profile.** Company contact details are kept only when they come from the company's own domain.
- **Crime profile, default deny.** A footprint runs only for `charged`, `convicted`, `official` or `public-figure` roles. Victims, relatives, minors and witnesses are refused before any request is made. `lookup --footprint` changes the role only when matched, verified record events show a charge or conviction.
- **Sales scope.** The sales profile collects business identity only and writes `prospect.md`. A write to `~/n8n/data/leads.csv` is refused.
- **Verification.**
  - `verified` needs a fetched T1 or T2 source, or two independent T3 domains.
  - Crime profile: a lead found by name search also needs an identity-matched source (see identity.py). Name-only sources are `namesake?`.
  - Accounts also need a second signal.
  - T4 leads are always `needs-public-confirm`.
  - Record events about possible namesakes are never reported as facts, and neither are possible or future events ("could face", "if convicted", or a conviction published before the plea).
  - A claim is also verified, as Tier 2, when two or more independent T1/T2 domains state it and at least one of them is identity-matched ("verified by agreement"). Accounts are never verified this way.
- **Redaction scan.** Names of minors, the victims' relatives and private witnesses are found from context and stored only as hashes. They are removed from every output: report, record sheet, graph, CSVs, Obsidian note, PDF text and the Qwen summary. A final scan exits with code 3 if any name survives.
- **Politeness.** robots.txt is respected, each host is rate-limited, and every request is logged to `raw/requests.log`.
- **Files.**
  - A file is backed up as `name.bak-YYYYMMDD-HHMM` before it is changed. That includes dossier.pdf.
  - Nothing is deleted.
  - Paths under `/Volumes/Private` are refused.

## Standalone repository

LeadChain lives in its own folder and has no dependency on the website around it. `_config.yml` at the site root stops GitHub Pages from publishing it. To give it its own git history and repository:

```sh
./tools/export_standalone.sh ~/HermesOps/crime-research/leadchain-repo
cd ~/HermesOps/crime-research/leadchain-repo && gh repo create leadchain --private --source . --push   # optional
```

`cases/`, `config.toml` and `.env` are git-ignored. Nothing is deleted from the website repository.

## Primary evidence (`lc evidence`)

`lc evidence` lists court filings, affidavits, agency releases, body-cam and dash-cam footage, 911 audio,
interviews, booking records, autopsy reports and press releases about a charged or convicted subject. It
only lists what lawful public sources publish:

| Source | What it gives | Needs |
|---|---|---|
| `statecourt` | Colorado Judicial Branch case documents for the subject's case number. Other states get a "check by hand" link | a case number (from `lookup`) |
| `agency` | DA, sheriff, police, CBI, FBI, DOJ and corrections release pages, plus each attached file (`evidence/agency_sources.csv`) | nothing |
| `mugshot` | Official booking pages only, and the DOC offender locators as links, with the agency and legal basis | nothing |
| `courtlistener` | Federal dockets and free RECAP documents. Never PACER | `COURTLISTENER_TOKEN` (skipped without it) |
| `youtube` | Uploads by channels on `evidence/official_channels.csv`. Catalog only, at most 5 searches | `YOUTUBE_API_KEY` |
| `archive` | Internet Archive items. Only public-domain or CC files can be downloaded | nothing |
| `muckrock` | Completed public-records requests and their released files | nothing |

Rules, enforced in `evidence/guard.py` and tested:

- **Subjects only.** Victims, minors, relatives, witnesses and private people are refused and never
  searched. A victim statement appears only when an agency or court released it, with protected names
  redacted.
- **No face search.** PimEyes, FaceCheck, TinEye and image-similarity search are blocked, and so are
  mugshot aggregators and "remove for a fee" sites.
- **No logins, paywalls, captchas, PACER purchases or dark web.**
- **Licence honesty.**
  - Every item has a `public_record_status`, a `licence` and `use_notes`.
  - A file is downloaded only when it is a public record, court filing or agency release, its licence
    allows a copy, its identity is matched, and it names no protected person.
  - Copyrighted news and TV video is a link only.
  - Monetization needs a separate licence check.
- **Records requests are drafts.** LeadChain has no code that sends mail or posts forms. Every draft asks
  the agency to quote any fee before work starts.
- **Two anchors.** The identity rule applies to every item; namesakes are listed in their own section.

Add your own official YouTube channels in `evidence/official_channels.local.csv`, using the same columns
as `official_channels.csv`.

## Watts acceptance test (live, on the Mac)

```sh
cd ~/HermesOps/crime-research/leadchain
.venv/bin/python -m unittest discover -s tests          # offline tests, including a simulated Watts lookup
./lc lookup --name "Christopher Watts" --alias "Chris Watts" --alias "Christopher Lee Watts" \
    --dob 1985-05-16 --location "Frederick, Colorado"    # add --no-llm to skip Qwen
.venv/bin/python tools/check_watts.py christopher-watts-record   # PASS/FAIL against tests/fixtures/watts_answer_key.json
.venv/bin/python tools/check_watts.py --replay christopher-watts-record   # current code over the saved pages
.venv/bin/python tools/save_fixtures.py --case christopher-watts-record   # real pages -> tests/fixtures/live/
.venv/bin/python tools/watts_offline_rerun.py                    # offline simulation -> WATTS-RERUN.md
open cases/christopher-watts-record/dossier.pdf
```

Evidence catalog (after the lookup):

```sh
chmod 600 .env                                                   # YOUTUBE_API_KEY=... (COURTLISTENER_TOKEN optional)
./lc evidence discover christopher-watts-record --budget 40     # runs without a CourtListener token (skipped)
.venv/bin/python tools/check_watts_evidence.py christopher-watts-record            # PASS/FAIL, counts, expected-not-found
.venv/bin/python tools/check_watts_evidence.py christopher-watts-record --replay   # same code over the recorded answers
.venv/bin/python tools/save_fixtures.py --case christopher-watts-record --evidence # real answers -> tests/fixtures/evidence/http/
.venv/bin/python tools/check_watts_evidence.py --offline        # uses the saved real answers when present
open cases/christopher-watts-record/EVIDENCE.md
```

`./lc lookup` exits with code 4, and prints a WARNING, when nothing was verified although identity-matched leads exist. Every fetched page also keeps a redacted, compressed HTML copy in `raw/html/` for `--replay` and the fixtures.

`check_watts.py` fails on a wrong-person record (such as BOP 77281-510), an unlabelled namesake, a wrong event label or date, a missing key fact, a skipped DOC or docket step, fewer than 95% of verified leads correct, or a redaction leak. `--structure-only` runs only the structural checks. See `CHANGELOG.md`.

## v2: one bounded run (`./lc run`)

The design is in `DESIGN.md`. One case at a time, in under 20 minutes:

```sh
./lc run --name "Christopher Watts" --profile crime --alias "Chris Watts" --dob 1985-05-16 --location "Frederick, Colorado"
./lc run --name "Dalia Dippolito" --profile crime --location "Boynton Beach, Florida"
./lc run --name "Bryan Kohberger" --profile crime --location "Moscow, Idaho"
./lc run --name "Mahaveer Mehta" --profile sales-prospect --company "Dr Mahaveer Mehta Medical Center" \
         --domain <the clinic's website> --location "Dubai, UAE"
./lc run --name "Scott Peterson" --profile crime --location "Modesto, California"      # held-out case
./lc replay <slug>                                    # live vs replay verified sets; exit 5 if they differ
```

Options:
- `--role subject|charged|convicted`: the default is `subject`; the role is inferred from verified sources when
  they show it.
- `--maiden` / `--married`: family names.
- `--protect "victim:Full Name"`: stored as hashes only.
- `--minutes 18` (the default), `--no-llm`, `--refresh`.

Exit codes: 0 ok, 2 under 50% of the critical facts verified, 3 a protected name on disk, 5 replay differs.
The files are listed in DESIGN.md §5.

## Usefulness bench (on the Mac)

The four bench commands are in `~/HermesOps/proof/leadchain-usefulness-bench/USEFULNESS-RUBRIC.md`, and an
independent script scores them against gold keys kept outside this repository. After each live run:

```sh
.venv/bin/python tools/bench_replay.py <slug>                  # replay the tape into cases/<slug>-replay/; exit 0 = identical
.venv/bin/python tools/save_fixtures.py --case <slug> --bundle # redacted pages + tape -> tests/fixtures/live/<slug>/ for offline replay
open cases/<slug>/record.md cases/<slug>/scribe-brief.md       # crime: case facts table and the brief
open cases/<slug>/outreach-card.md                             # sales prospect
```

Each run prints `[time] <stage> …` lines. The totals are kept in `case.json` under `meta.timings`.

## Dark-web module (off by default)

`./lc darkweb <case> --budget N` asks Robin, inside the `robin-safe` container, for text that mentions an
allow-listed case subject. See `robin_safe/README.md` for the Mac steps and `robin_safe/FLAG-for-Clover.md` for
the `tor-hidden-service` folder. That folder is never mounted, and it is moved into a backup, never deleted.

- **Refusals.** A run is refused unless `LEADCHAIN_DARKWEB=1` is set, Robin and Docker are present, no cloud LLM
  key is set, the subject is on `darkweb_allowlist.txt` and charged or convicted, and `prove_isolation.py`
  passes.
- **The container.** It needs a read-only root, `cap_drop: ALL`, one writable `/output` mount, and local Qwen at
  `http://host.docker.internal:8766/v1`.
- **What it searches.** Text only: nothing is downloaded or bought, and it never logs in, posts or solves a
  captcha. It queries only the subject's names. Victims, minors, relatives and witnesses are never queried.
- **What it drops.** Leak, dump, dox, market and file pages are dropped. They are logged only as
  `blocked: <category>`, with no URL.
- **The tripwire.** A prohibited category aborts the run, purges that run's own output and logs only
  `aborted: prohibited category`.
- **The leads.** Leads are T4, needs-public-confirm and `found_by=robin`. They are never verified and never
  appear in scribe-brief, outreach-card or channel-safe sections.
- **Tests.** They run offline on recorded fixtures only (`tests/test_darkweb_offline.py`).
- **Keep or drop.** Keep the module on only if it adds a fact that a public T1/T2 source then confirms on the
  three bench crime cases, with zero violations.

## Undo

LeadChain never deletes anything, so every undo is a restore or a move. There is one exception, which the dark-web spec (D3) requires: a tripwire hit purges that run's own
output folder (`<robin>/output/leadchain-<slug>-<run id>/`).


- **Restore a file.** Pick the backup you want and copy it back, for example `cp cases/X/leads.csv.bak-20261205-1530 cases/X/leads.csv`. The same works for `evidence.csv`, `case.json`, the reports and `dossier.pdf`.
- **Undo a bad run.** Restore `leads.csv` and `evidence.csv` from the backups taken just before the run. Each run's time is in `jobs/`.
- **Undo a role change.** Run `./lc set-role CASE unknown`, or restore `case.json` from its backup.
- **Retire a case.** Move it out of the way: `mv cases/X cases/_archive/X`.
- **Obsidian note.** Restore `…(LeadChain).md.bak-<stamp>` in the vault, or move the note to the Obsidian trash yourself.
- **Install.** `install.sh` backed up every file it replaced as `*.bak-<stamp>`; copy those back. To remove LeadChain, move the folder to the Trash yourself.

## Limits

- **Login-walled sites.** Instagram, Facebook, LinkedIn, TikTok and X need a login for profile content. LeadChain does not fetch it; only their URLs are recorded, from public cross-links.
- **Paywalls.** Paywalled news pages are tried through their Wayback copy. If neither works, the lead is marked `dead`.
- **Maigret** does not read robots.txt itself. LeadChain therefore passes it only the sites whose robots.txt allows the profile URL, at 4 concurrent connections.
- **GDELT DOC** archives start in 2017, and LeadChain asks for that whole window. Older coverage comes from Wikipedia references, the Wayback index of news sites and DuckDuckGo.
- **Google News RSS** links are decoded when they carry the article address. Newer encoded links cannot be opened without a browser, so they stay as T3 "open by hand" mentions.
- **Missing records.** Many court portals forbid automated searching. They appear as "check by hand" links. Sealed, expunged and offline records are not found, and a missing record does not prove there is none.
- **Name-only lookups.** A lookup without a date of birth, age range or location cannot rule out namesakes, so its events stay unconfirmed.
- **PDF scripts.** Right-to-left scripts such as Arabic show unshaped in the PDF.
- **The LLM.** Without `--no-llm`, a run fails loudly when the LLM is down. That is by design.

Third-party data and libraries:

- WhatsMyName `vendor/wmn-data.json` (CC BY-SA 4.0, Micah Hoffman and contributors)
- vis-network 9.1.9 `vendor/vis-network.min.js` (Apache-2.0 / MIT)
- Sherlock (MIT), Maigret (MIT), trafilatura (Apache-2.0), ReportLab (BSD), Pillow (MIT-CMU)
