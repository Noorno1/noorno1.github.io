# LeadChain

LeadChain is a local research tool for public digital footprints. It serves two kinds of work: true-crime case research (the convicted or charged subject only) and business-identity research for sales.

Every finding is a **lead** in a chain. A lead records:

- its parents (what it came from) and its children (what it points to);
- its source and source tier;
- its verification status;
- the raw page text it came from, with a SHA-256 hash and a timestamp.

Leads are stored in `cases/<slug>/`.

```
cases/<slug>/
  case.json        subject, profile, people and their roles (victim/relative/minor/... = protected)
  leads.csv        lead_id, parent_ids, case, type, summary, source_url, source_tier, status,
                   confidence, found_by, depth, created_at, notes
  evidence.csv     which fetched source backs which lead (url, tier, kind, raw file, sha256)
  raw/             redacted page text (*.txt, with original + stored SHA-256 and fetch time)
  raw/requests.log every request: allowed, refused by robots.txt or by a guardrail
  jobs/            one JSON per run; status is "finished" only if every step succeeded
  report.md        timeline, verified chains, open leads, dead ends, needs-public-confirm, media + licences,
                   and a channel-safe section (verified T1/T2 only)
  prospect.md      sales profile only
  graph.html       self-contained offline graph (vis-network inlined)
```

## Setup (Mac Studio)

1. Copy the project in place. `install.sh` backs up every file it would overwrite as `name.bak-YYYYMMDD-HHMM`. It never deletes anything.
   ```sh
   ./install.sh                     # installs to ~/HermesOps/crime-research/leadchain
   cd ~/HermesOps/crime-research/leadchain
   ```
   The installer creates `.venv` with `/opt/homebrew/bin/python3` and installs `maigret` and `Pillow`. No model is downloaded.
2. Point LeadChain at your local LLM. Use the endpoint and model named in **SPEC-FOR-CLAUDE.md**:
   ```sh
   cp config.toml.example config.toml   # edit [llm] base_url and model
   ```
   Environment variables override the file. They are `LEADCHAIN_LLM_URL`, `LEADCHAIN_LLM_MODEL`, `LEADCHAIN_CASES`, `LEADCHAIN_OBSIDIAN`, `COURTLISTENER_TOKEN`, `OPENCORPORATES_TOKEN` and `COMPANIES_HOUSE_KEY`. The three API keys are free and optional.
3. Run the tests. They need no network access:
   ```sh
   .venv/bin/python -m unittest discover -s tests -v
   ```

## Commands

Run every command through `./lc`, which uses the venv.

| Command | What it does |
|---|---|
| `./lc new-case --name N --profile crime\|sales-prospect\|client-research [--case-name] [--alias] [--username] [--dob] [--age-range] [--location] [--employer] [--role] [--company] [--domain] [--photo]` | Creates the case and its root lead |
| `./lc add-person CASE --name N --role victim\|minor\|relative\|witness\|convicted\|charged\|official\|public-figure` | Records a person's role. Protected roles never get a footprint. The names of minors and relatives are redacted everywhere. |
| `./lc add CASE --type T --summary S [--parent L0001] [--url U]` | Adds a lead by hand |
| `./lc link CASE PARENT CHILD` | Links two leads |
| `./lc set-status CASE L0007 verified\|dead\|open\|needs-public-confirm` | Changes a lead's status. Setting `verified` without qualifying evidence is refused. |
| `./lc expand CASE [--depth 4] [--budget 60] [--no-llm] [--no-usernames]` | Seeds the footprint, records and media modules, then follows open leads, T1 first |
| `./lc footprint CASE [--person N]` | Runs module 1 on its own |
| `./lc records CASE` | Runs module 2 on its own |
| `./lc media CASE [--historic]` | Runs module 3 on its own |
| `./lc image CASE --photo P \| --url U` | Image provenance: EXIF, hashes and reverse-search links |
| `./lc report CASE [--no-obsidian]` | Writes report.md, graph.html, prospect.md (sales only) and the Obsidian note |
| `./lc graph CASE` | Writes graph.html only |
| `./lc list` | Lists cases |

Exit codes:

- `0`: ok
- `2`: usage error
- `3`: refused by a guardrail
- `4`: the LLM was unavailable; the job is marked `failed`
- `5`: the run failed, for example because no source was reachable; the job is marked `failed`

## Examples

```sh
# Crime: the convicted subject only. Victims and relatives are recorded as protected first.
./lc new-case --name "Christopher Watts" --alias "Chris Watts" --profile crime \
   --case-name "Watts family murders" --role convicted --location "Frederick, Colorado" --slug watts-family-murders
./lc add-person watts-family-murders --name "Bella Watts" --role minor
./lc add-person watts-family-murders --name "Sandi Rzucek" --role relative
./lc expand watts-family-murders --depth 4 --budget 120
./lc report watts-family-murders
open cases/watts-family-murders/graph.html

# Sales: business identity only
./lc new-case --name "Kim Thompson" --profile sales-prospect --company "RAW Coffee Company" \
   --domain rawcoffeecompany.com --location "Al Quoz, Dubai, UAE" --slug raw-coffee-company
./lc expand raw-coffee-company --depth 3 --budget 40
./lc report raw-coffee-company        # -> cases/raw-coffee-company/prospect.md

# A refused footprint (exit 3)
./lc footprint watts-family-murders --person "Sandi Rzucek"

# All acceptance tests. Output goes to the screen and to acceptance-output-<stamp>.txt.
./run_acceptance.sh                   # add --no-llm to use heuristics instead of the local LLM
```

## Modules

- **footprint.py**: username discovery.
  - It runs WhatsMyName through LeadChain's own fetcher, so robots.txt, rate limits and the request log all apply.
  - It also runs Maigret, with a site database pre-filtered by robots.txt and by the guardrails.
  - It fetches public profile pages that load without a login.
  - It searches the web and news (DuckDuckGo HTML, GDELT), Wikipedia (whose cited references become leads), Wikidata and the Wayback Machine.
  - A username match stays unverified until a second signal confirms it: a cross-link, matching bio details, or the same profile-image dHash.
- **records.py**:
  - CourtListener search (opinions and RECAP)
  - DOJ press releases API
  - FBI public API
  - OpenCorporates and Companies House, when a key is set
  - State court portals, NamUs, FBI search and the UAE National Economic Register as links only
- **media.py**: GDELT, Chronicling America, Internet Archive and Wikimedia Commons. Every media lead records its licence. Items without a clear licence are marked "do not publish".
- **image_provenance.py**:
  - EXIF data. GPS and serial numbers are reported only as "present" and are never stored.
  - SHA-256, aHash, dHash and pHash.
  - TinEye, Bing Visual Search and Google Lens links.
  - There is no face recognition.
- **expand.py**: a job runner with a depth cap and a budget.
  - Before any work it checks that the LLM is usable.
  - The LLM is used only for relevance and summaries. Fact sentences are extracted by plain code.
  - Corroboration is plain string matching across stored raw pages.
  - If the LLM returns 503 "Loading", it polls with backoff for up to 10 minutes and then fails loudly. The job is marked `failed` and never `finished`.
- **graph.py**: an offline "light table" view. Colour shows status and shape shows tier (T1 square, T2 diamond, T3 dot, T4 triangle). Selecting a lead lights up its chain of custody back to the case root and dims the rest. The dossier panel shows the lead text, its source and saved copies, the chain, and the leads that follow from it. You can search and filter by status, the footprint is collapsed into a cluster, and the page works on a phone.
- **report.py**: report.md and prospect.md. **obsidian.py** writes `~/Obsidian/fts-ops/<Case> — <kind> (LeadChain).md`, which links to [[Tabish]] and to the report.
- **robin_hook.py**: an inactive hook. It can import Robin's JSONL output as T4 leads, which are always needs-public-confirm. LeadChain itself refuses `.onion` hosts.

## Guardrails (enforced in code: guardrails.py, store.py, net.py)

- **Public data only.** These are blocked:
  - logins, password-reset and account-recovery paths;
  - people-search and data-broker sites;
  - breach and leak databases;
  - face-search services;
  - `.onion` hosts.

  Holehe-style modules are refused at startup.
- **Redaction.** Personal phone numbers, personal emails, street addresses, villa or flat numbers and GPS coordinates are redacted before anything is stored, in raw files and in leads. Names of minors and relatives are replaced with labels.
- **Sales profile.** Company contact details are kept only when they come from the company's own domain.
- **Crime profile, default deny.** A footprint runs only for `charged`, `convicted`, `official` or `public-figure` roles. Victims, relatives, minors and witnesses are refused before any request is made.
- **Sales scope.** The sales profile collects business identity only and writes `prospect.md`. A write to `~/n8n/data/leads.csv` is refused.
- **Verification.** `verified` needs a fetched T1 or T2 source, or two independent T3 domains. Accounts also need a second signal. T4 leads are always `needs-public-confirm`.
- **Politeness.** robots.txt is respected, each host is rate-limited, and every request is logged to `raw/requests.log`.
- **Files.**
  - A file is backed up as `name.bak-YYYYMMDD-HHMM` before it is changed.
  - Nothing is deleted.
  - Paths under `/Volumes/Private` are refused.

## Undo

LeadChain never deletes anything, so every undo is a restore or a move:

- **Restore a file.** Pick the backup you want and copy it back, for example `cp cases/X/leads.csv.bak-20261205-1530 cases/X/leads.csv`. The same works for `evidence.csv`, `case.json` and the reports.
- **Undo a bad run.** Restore `leads.csv` and `evidence.csv` from the backups taken just before the run. Each run's time is in `jobs/`.
- **Retire a case.** Move it out of the way: `mv cases/X cases/_archive/X`.
- **Obsidian note.** Restore `…(LeadChain).md.bak-<stamp>` in the vault, or move the note to the Obsidian trash yourself.
- **Install.** `install.sh` backed up every file it replaced as `*.bak-<stamp>`; copy those back. To remove LeadChain, move the folder to the Trash yourself.

## Limits

- Instagram, Facebook and LinkedIn need a login for profile content. LeadChain does not fetch it; only their URLs are recorded.
- Paywalled news pages are tried through their Wayback copy. If neither works, the lead is marked `dead`.
- Maigret does not read robots.txt itself. LeadChain therefore passes it only the sites whose robots.txt allows the profile URL, at 4 concurrent connections.
- GDELT DOC covers roughly the last 3 months. Older coverage comes from Wikipedia references, DuckDuckGo and archives.
- Without `--no-llm`, a run fails loudly when the LLM is down. That is by design.

Third-party data:

- WhatsMyName `vendor/wmn-data.json` (CC BY-SA 4.0, Micah Hoffman and contributors)
- vis-network 9.1.9 `vendor/vis-network.min.js` (Apache-2.0 / MIT)
