# robin-safe (section D): steps for the Mac

The dark-web module is **off by default**. These steps only prepare it; nothing here runs Tor in the build.

1. Back up first: `cp env.safe.example env.safe.example.bak-$(date +%Y%m%d-%H%M)` inside `~/HermesOps/tools/robin`
   (if it exists). Robin's own `docker-compose.yml` is left as it is: LeadChain uses its own file name
   (`docker-compose.robin-safe.yml`), so the two never collide (retest 6, R6).
2. Copy `docker-compose.robin-safe.yml`, `env.safe.example` and `robin_safe_run.py` from this folder into
   `~/HermesOps/tools/robin`. The env example now says port **8766** (the old one said 8765).
   `cp env.safe.example env.safe && chmod 600 env.safe`. Put no cloud key in it.
3. In `robin_safe_run.py`, adapt the two marked imports to the installed Robin version (its onion search and its
   text scraper). They are the only Robin-specific lines.
4. Do **not** mount `tor-hidden-service`. Flag it to Clover to move into a backup (see `FLAG-for-Clover.md`).
5. Prove the isolation: `python3 leadchain/robin_safe/prove_isolation.py --file ~/HermesOps/tools/robin/docker-compose.robin-safe.yml`.
   Check health: `docker compose -f ~/HermesOps/tools/robin/docker-compose.robin-safe.yml run --rm robin-safe --health`
   must print `health: Tor up; local Qwen reachable`. `./lc run` does both and, if either fails, reports
   `dark web skipped: <reason>` and carries on.
   Every line must say PASS.
6. Add the subject to `leadchain/darkweb_allowlist.txt` (one name per line; charged or convicted case subjects
   only; never a victim, minor, relative or witness).
7. Turn it on for one run: `LEADCHAIN_DARKWEB=1 ./lc darkweb <case> --budget 4`. LeadChain runs
   prove_isolation first, refuses if a cloud LLM key is set, and writes `cases/<case>/darkweb/leads.jsonl` and
   `query-log.jsonl`.

Keep it on only if, on the three bench crime cases, it adds a fact that a T1/T2 source then confirms, with zero
violations (no blocked category kept, no tripwire, no protected name in a query or lead).
