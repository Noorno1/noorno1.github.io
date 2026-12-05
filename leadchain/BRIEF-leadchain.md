# BRIEF: LeadChain

For Hermes agents and queue runners. LeadChain is a local research tool. It turns a case subject (name, date of birth, location) into a chain of sourced leads and writes four outputs: `report.md`, `dossier.pdf`, `graph.html` and an Obsidian case note.

## What to run

| Goal | Command |
|---|---|
| New crime case | `./lc new-case --name "Full Name" --profile crime --role convicted --dob YYYY-MM-DD --location "City, State" [--case-number N] [--slug s]` |
| Import a research pack | `./lc seed-pack <pack-folder> [--case slug]` (markdown links, bare URLs and CSV `url` columns become leads) |
| Queue the expansion | `./lc queue-job <slug> --depth 3 --budget 80` writes a `.job` file to the queue folder |
| Run a `.job` by hand | `./tools/run_job.sh <file.job>` |
| One-step record lookup | `./lc lookup --name "Full Name" --dob YYYY-MM-DD --location "City, State"` |
| Outputs | `./lc report <slug>` writes `report.md`, `dossier.pdf`, `graph.html` and the Obsidian note |

A `.job` file holds `KEY=VALUE` lines:

- `CMD` runs `expand` with the depth and budget caps, plus `--max-handles` and `--handle-seconds`;
- `PRE` waits for the local Qwen (up to 10 min);
- `POST` writes the report;
- `TIMEOUT_S` is sized from the budget.

## Exit codes

| Code | Meaning | Retry? |
|---|---|---|
| 0 | Finished | n/a |
| 3 | Refused by a guardrail (for example a footprint for a victim, a minor or a relative) | Never |
| 4 | Local LLM unavailable after the 10-minute wait | Retry later |
| 5 | Failed; see `cases/<slug>/jobs/*.json` | Fix the cause first |

Leads are saved after every new lead, so a killed job keeps what it found.

## Reading the results

- **verified**: the lead has a fetched T1 (court or government) or T2 (established news) source, or two independent T3 sources. In the crime profile, a lead found by name search also needs the source to name the subject in full and agree on a DOB, an age at the source's date, a location or a case number.
- **namesake?**: the source matches the name only. Listed under "Possible namesakes (not this person)". Never use these leads.
- **needs-public-confirm**: forums, mugshot aggregators (T4, never publish) and dark web.
- **Sources unavailable during this run** (top of the report): rate-limited or bot-challenged sources. Re-queue later.

## Hard rules (do not change)

- Public data only. No logins, paid people-search, data brokers or breach data. No password-reset or account probing (no holehe).
- Footprints only for charged or convicted subjects, officials and public figures. Victims, minors, relatives and witnesses are refused.
- No face recognition. Photos are kept for provenance only.
- No private addresses, phone numbers or family details. They are redacted before storage.
- No dark web (`.onion` is refused). Never write to `~/n8n/data/leads.csv`. Tokens come from env or `config.toml`, never from code.
- Every request respects robots.txt, is rate-limited and is logged in `cases/<slug>/raw/requests.log`.
