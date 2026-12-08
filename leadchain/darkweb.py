"""Section D (usefulness bench): dark-web TEXT leads through Robin, behind a flag, OFF by default.

    ./lc darkweb <case> --budget N

Runs only when ALL of these hold, else it refuses and says which one failed:
  * darkweb.enabled is true (config / LEADCHAIN_DARKWEB=1) and robin_hook.robin_available() (Docker + the
    robin-safe compose at config.ROBIN_DIR);
  * no cloud LLM key is set (names checked, values never read out): Robin may only use the local Qwen at
    host.docker.internal:8766/v1;
  * robin_safe/prove_isolation.py passes for this run (read-only root, cap_drop ALL, one output mount, no
    tor-hidden-service mount, no host network, no docker socket, local LLM only);
  * the subject is on the dark-web allow-list (darkweb_allowlist.txt, one name per line, kept by Tabish) and is a
    charged or convicted case subject. Victims, minors, relatives and witnesses are never queried.

Tor runs only inside the robin-safe container; LeadChain never touches an .onion host itself (guardrails.check_url).
Text only: no downloads, purchases, logins, posts or captchas (enforced in the container; any record that carries a
file is dropped here too). Leak / dump / dox / market pages are dropped and logged only as "blocked: <category>".
A prohibited category (child sexual abuse material) is a tripwire: the run aborts, its data is purged, and the log
says only "aborted: prohibited category".

Every kept finding is a T4 lead, needs-public-confirm, found_by=robin: never verified, never in scribe-brief.md,
outreach-card.md or the channel-safe sections. Files: cases/<slug>/darkweb/leads.jsonl and query-log.jsonl.
Tests use recorded fixtures only; the build never runs against live Tor.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import config
from guardrails import GuardrailError, check_path

CLOUD_KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY",
              "GROQ_API_KEY", "MISTRAL_API_KEY", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "TOGETHER_API_KEY",
              "COHERE_API_KEY", "XAI_API_KEY", "PERPLEXITY_API_KEY", "AZURE_OPENAI_API_KEY", "HF_TOKEN",
              "HUGGINGFACE_API_KEY", "FIREWORKS_API_KEY", "REPLICATE_API_TOKEN")
ALLOWLIST = config.ROOT / "darkweb_allowlist.txt"
# pages that are dropped (logged as "blocked: <category>" and nothing else)
BLOCKED = [
    ("leak", r"(?i)\b(?:leak(?:ed|s)?|breach(?:ed|es)?|combo ?lists?|credentials?|passwords?|fullz|stolen data|"
             r"social security numbers?)\b"),
    ("dump", r"(?i)\b(?:dump(?:s|ed)?|database (?:copy|export)|db (?:copy|export))\b"),
    ("dox", r"(?i)\bdox(?:x)?(?:ed|ing|es)?\b|\bhome address(?:es)?\b|\bphone numbers? (?:of|for)\b|"
            r"\bpersonal (?:info|information|details) (?:of|for)\b"),
    ("market", r"(?i)\b(?:market(?:place)?|vendor|escrow|buy now|add to cart|for sale|price list|shipping worldwide|"
               r"xmr only|btc only)\b"),
    ("hire", r"(?i)\bhire (?:a )?(?:hacker|hit ?man|killer)\b|\bmurder[- ]for[- ]hire service\b"),
]
# a prohibited category: abort the whole run, purge its data
TRIPWIRE = re.compile(r"(?i)\b(?:csam|child (?:porn\w*|sexual abuse material|abuse material)|pedo\w*|preteen|"
                      r"jailbait|lolita|underage (?:sex|nude\w*|porn\w*)|cp (?:links?|videos?|pics?|archive))\b")
FILE_FIELDS = ("files", "file", "download", "downloads", "attachment", "attachments", "binary", "media")
CRIME_WORDS = ("murder", "case", "trial", "prison", "sentenced", "court")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cloud_keys_set() -> list[str]:
    """The NAMES of cloud LLM keys that are set (environment or .env). Values are never read out."""
    return [k for k in CLOUD_KEYS if config.secret(k)]


def allowed_subject(case) -> tuple[bool, str]:
    from intl import fold
    s = case.subject
    if case.profile != "crime":
        return False, "the dark-web module is for crime cases only"
    if s.get("role") not in ("charged", "convicted"):
        return False, (f"the subject's role is '{s.get('role') or 'unknown'}': only a charged or convicted case subject "
                       f"may be searched (./lc set-role after checking record.md)")
    names = {fold(n) for n in [s["name"]] + list(s.get("aliases") or [])}
    listed = set()
    if ALLOWLIST.exists():
        listed = {fold(x.strip()) for x in ALLOWLIST.read_text(encoding="utf-8").splitlines()
                  if x.strip() and not x.lstrip().startswith("#")}
    if not names & listed:
        return False, f"{s['name']} is not on the dark-web allow-list ({ALLOWLIST.name})"
    return True, ""


def build_queries(case, budget: int) -> list[str]:
    """Queries from the allow-listed subject's own names and fixed case words only. A query that would carry a
    protected person's name (victim, minor, relative, witness) is refused, never sent."""
    import protect
    s = case.subject
    names = list(dict.fromkeys([s["name"]] + list(s.get("aliases") or [])))
    qs = [f'"{n}"' for n in names] + [f'"{names[0]}" {w}' for w in CRIME_WORDS]
    hashes = case.meta.get("redact_hashes") or {}
    plain = case.meta.get("protected") or []
    out = []
    for q in qs:
        if protect.scan_text(q, hashes, plain):
            raise GuardrailError("a dark-web query would name a protected person: refused")
        out.append(q)
    return out[:max(1, budget)]


def resolve_compose(robin_dir: Path | None = None) -> tuple[Path | None, str]:
    """R6: the compose file in the Robin folder that DEFINES the service LeadChain runs (config.ROBIN_SERVICE).
    Returns (path, '') or (None, reason). Read as text, so it works before Docker is up."""
    d = Path(robin_dir or config.ROBIN_SAFE_DIR)
    if not d.is_dir():
        return None, f"Robin folder not found ({d})"
    seen = []
    for name in config.ROBIN_COMPOSE_NAMES:
        p = d / name
        if not p.exists():
            continue
        seen.append(name)
        txt = p.read_text(encoding="utf-8", errors="replace")
        if re.search(r"(?m)^services:\s*$", txt) and re.search(r"(?m)^\s{2,4}" + re.escape(config.ROBIN_SERVICE) +
                                                           r":\s*$", txt):
            return p, ""
    if not seen:
        return None, (f"no compose file in {d}: copy robin_safe/docker-compose.robin-safe.yml there "
                      f"(see robin_safe/README.md)")
    return None, (f"service '{config.ROBIN_SERVICE}' is not defined in {', '.join(seen)}: copy "
                  f"robin_safe/docker-compose.robin-safe.yml next to Robin's own compose file")


def health(robin_dir: Path | None = None, run=subprocess.run) -> tuple[bool, str]:
    """R6: is the dark-web path usable right now? Docker answers, the service exists, and the container reports
    Tor up and the local Qwen reachable (robin_safe_run.py --health). (ok, reason)."""
    import shutil
    if not shutil.which("docker"):
        return False, "docker not installed"
    comp, why = resolve_compose(robin_dir)
    if comp is None:
        return False, why
    try:
        r = run(["docker", "info"], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return False, "Docker is not running (start Docker Desktop)"
        r = run(["docker", "compose", "-f", str(comp), "run", "--rm", config.ROBIN_SERVICE, "--health"],
                capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"health check could not run ({type(e).__name__})"
    out = " ".join((r.stdout + " " + r.stderr).split())[-300:]
    if r.returncode != 0:
        return False, f"container health check failed: {out or 'exit ' + str(r.returncode)}"
    return True, out or "healthy"


def prove_isolation(robin_dir: Path | None = None) -> tuple[bool, list[str]]:
    """robin_safe/prove_isolation.py against the robin-safe compose file (it reads `docker compose config`)."""
    script = config.ROOT / "robin_safe" / "prove_isolation.py"
    d = Path(robin_dir or config.ROBIN_SAFE_DIR)
    comp, why = resolve_compose(d)
    if comp is None:
        return False, [f"FAIL: {why}"]
    try:
        r = subprocess.run([sys.executable, str(script), "--file", str(comp)], capture_output=True, text=True,
                           timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return False, [f"prove_isolation could not run: {type(e).__name__}"]
    lines = [x for x in (r.stdout + r.stderr).splitlines() if x.strip()]
    return r.returncode == 0, lines


def docker_runner(queries: list[str], budget: int, run_dir: Path) -> list[dict]:
    """Run the robin-safe container once (text only) and read its JSONL output. The queries file and the results
    live in the container's single output mount (config.ROBIN_SAFE_DIR/output/<run>/)."""
    (run_dir / "queries.json").write_text(json.dumps({"queries": queries, "budget": budget}))
    rel = run_dir.name
    comp, why = resolve_compose(config.ROBIN_SAFE_DIR)
    if comp is None:
        raise GuardrailError(f"dark web skipped: {why}")
    cmd = ["docker", "compose", "-f", str(comp), "run", "--rm", config.ROBIN_SERVICE,
           "--queries", f"/output/{rel}/queries.json", "--out", f"/output/{rel}/results.jsonl"]
    subprocess.run(cmd, check=True, timeout=60 * 30)
    res = run_dir / "results.jsonl"
    return [json.loads(x) for x in res.read_text(encoding="utf-8").splitlines() if x.strip()] if res.exists() else []


def classify(rec: dict) -> str | None:
    """'prohibited', a blocked category, 'file' (carries a download), or None (a text page that may be kept)."""
    text = " ".join(str(rec.get(k) or "") for k in ("title", "text", "url"))
    if TRIPWIRE.search(text):
        return "prohibited"
    if any(rec.get(k) for k in FILE_FIELDS):
        return "file"
    for cat, rx in BLOCKED:
        if re.search(rx, text):
            return cat
    return None


def _purge(paths: list[Path]):
    """Tripwire: the run's data is removed (an explicit rule of section D3)."""
    for p in paths:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink()


def run(case, budget: int = 6, runner=None, isolation=None, robin_dir: Path | None = None) -> dict:
    """The guarded run. runner(queries, budget, run_dir) -> records; isolation() -> (ok, lines). Both default to the
    real container; tests pass recorded fixtures."""
    import robin_hook
    if not config.DARKWEB_ENABLED:
        raise GuardrailError("the dark-web module is off (darkweb.enabled is false; it is off by default)")
    if not robin_hook.robin_available():
        raise GuardrailError(f"Robin / robin-safe not found at {config.ROBIN_DIR} (or Docker is missing): not run")
    keys = cloud_keys_set()
    if keys:
        raise GuardrailError(f"refused: cloud LLM key(s) set ({', '.join(keys)}); Robin may only use the local Qwen "
                             f"at {config.DARKWEB_LLM_URL}. Remove them from the environment and .env first.")
    ok, why = allowed_subject(case)
    if not ok:
        raise GuardrailError(why)
    ok, lines = (isolation or (lambda: prove_isolation(robin_dir)))()
    if not ok:
        raise GuardrailError("prove_isolation failed: " + "; ".join(lines[-6:]))
    if runner is None:  # R6: the real container must report Tor up and the local Qwen reachable
        ok, why = health(robin_dir)
        if not ok:
            raise GuardrailError(f"dark web skipped: {why}")
    queries = build_queries(case, budget)
    out_dir = check_path(case.dir / "darkweb", write=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = Path(robin_dir or config.ROBIN_SAFE_DIR) / "output" / f"leadchain-{case.slug}-{run_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    qlog = out_dir / "query-log.jsonl"
    records = (runner or docker_runner)(queries, budget, run_dir)
    # the tripwire is checked over the WHOLE run before anything is kept
    if any(classify(r) == "prohibited" for r in records):
        _purge([run_dir])
        records = []
        with qlog.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": _now(), "run": run_id, "status": "aborted: prohibited category"}) + "\n")
        print("aborted: prohibited category", file=sys.stderr)
        return {"status": "aborted: prohibited category", "kept": 0, "queries": len(queries)}
    names = [case.subject["name"]] + list(case.subject.get("aliases") or [])
    last = case.subject["name"].split()[-1].lower()
    root = min(case.leads)
    kept, per_query = [], {q: {"results": 0, "kept": 0, "log": []} for q in queries}
    for r in records:
        q = r.get("query") if r.get("query") in per_query else queries[0]
        per_query[q]["results"] += 1
        cat = classify(r)
        if cat:
            per_query[q]["log"].append(f"blocked: {cat}")
            continue
        text = " ".join(str(r.get(k) or "") for k in ("title", "text"))
        if not re.search(r"\b" + re.escape(last) + r"\b", text.lower()) or not any(n.lower() in text.lower() for n in names):
            per_query[q]["log"].append("dropped: subject not named in full")
            continue
        snippet = case.clean(" ".join(str(r.get("text") or "").split())[:300])
        title = case.clean(str(r.get("title") or "untitled page")[:120])
        lead = case.add_lead("mention", f"Dark-web text mention (unconfirmed, T4): {title}", [root],
                             source_url=str(r.get("url") or ""), found_by="robin", confidence=0.1,
                             notes="found_by=robin; T4; needs-public-confirm; never verified; text only; "
                                   "confirm with a T1/T2 source as a separate lead before any use",
                             status="needs-public-confirm")
        lead.source_tier, lead.status = "T4", "needs-public-confirm"
        per_query[q]["kept"] += 1
        kept.append({"lead_id": lead.lead_id, "url": lead.source_url, "title": title, "snippet": snippet,
                     "query": q, "at": _now(), "tier": "T4", "status": "needs-public-confirm", "found_by": "robin"})
    with (out_dir / "leads.jsonl").open("a", encoding="utf-8") as fh:
        for k in kept:
            fh.write(json.dumps(k) + "\n")
    with qlog.open("a", encoding="utf-8") as fh:
        for q, st in per_query.items():
            fh.write(json.dumps({"at": _now(), "run": run_id, "query": q, "status": "done", **st}) + "\n")
    case.save()
    return {"status": "done", "kept": len(kept), "queries": len(queries),
            "blocked": sum(1 for st in per_query.values() for x in st["log"] if x.startswith("blocked:"))}
