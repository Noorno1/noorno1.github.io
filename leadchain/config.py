"""LeadChain configuration.

Every path and endpoint can be overridden with an environment variable or
with config.toml next to this file. Nothing here is secret.
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _load_toml() -> dict:
    p = ROOT / "config.toml"
    if p.exists():
        with p.open("rb") as fh:
            return tomllib.load(fh)
    return {}


_T = _load_toml()


def _load_dotenv() -> dict:
    """Secrets live only in .env (chmod 600) next to this file, or the file named by LEADCHAIN_ENV_FILE: KEY=VALUE
    lines. Values are read by name and never printed or logged. A .env readable by others gives a warning."""
    p = Path(os.environ.get("LEADCHAIN_ENV_FILE", ROOT / ".env")).expanduser()
    out: dict[str, str] = {}
    if not p.is_file():
        return out
    try:
        if p.stat().st_mode & 0o077:
            import sys
            print(f"warning: {p} is readable by other users; run: chmod 600 {p}", file=sys.stderr)
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            out[k] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


_ENV = _load_dotenv()


def _get(section: str, key: str, env: str, default):
    if env in os.environ:
        return os.environ[env]
    if env in _ENV:
        return _ENV[env]
    return _T.get(section, {}).get(key, default)


def secret(name: str) -> str:
    """A secret by name (environment, then .env). Never print or store the value."""
    return os.environ.get(name) or _ENV.get(name, "")


CASES_DIR = Path(os.path.expanduser(_get("paths", "cases_dir", "LEADCHAIN_CASES", str(ROOT / "cases"))))
OBSIDIAN_DIR = Path(os.path.expanduser(_get("paths", "obsidian_dir", "LEADCHAIN_OBSIDIAN", "~/Obsidian/fts-ops")))
_q = _get("hermes", "queue_dir", "LEADCHAIN_HERMES_QUEUE", "")
HERMES_QUEUE_DIR = Path(os.path.expanduser(_q)) if _q else None
OBSIDIAN_HUB = _get("obsidian", "hub", "LEADCHAIN_OBSIDIAN_HUB", "Tabish")
VENV_DIR = Path(os.path.expanduser(_get("paths", "venv_dir", "LEADCHAIN_VENV", str(ROOT / ".venv"))))
ROBIN_DIR = Path(os.path.expanduser(_get("paths", "robin_dir", "LEADCHAIN_ROBIN", "~/HermesOps/tools/robin")))
WMN_DATA = Path(os.path.expanduser(_get("paths", "wmn_data", "LEADCHAIN_WMN", str(ROOT / "vendor" / "wmn-data.json"))))

# Local LLM (OpenAI-compatible). Set base_url/model from SPEC-FOR-CLAUDE.md.
LLM_BASE_URL = _get("llm", "base_url", "LEADCHAIN_LLM_URL", "http://127.0.0.1:8766/v1")
LLM_MODEL = _get("llm", "model", "LEADCHAIN_LLM_MODEL", "local-model")
LLM_API_KEY = _get("llm", "api_key", "LEADCHAIN_LLM_KEY", "not-needed")
LLM_LOADING_MAX_WAIT = float(_get("llm", "loading_max_wait_s", "LEADCHAIN_LLM_MAX_WAIT", 600))
LLM_TIMEOUT = float(_get("llm", "timeout_s", "LEADCHAIN_LLM_TIMEOUT", 180))
LLM_MAX_TOKENS = int(_get("llm", "max_tokens", "LEADCHAIN_LLM_MAX_TOKENS", 600))
# send chat_template_kwargs.enable_thinking=false (dropped automatically if the server rejects it)
LLM_NO_THINK = str(_get("llm", "disable_thinking", "LEADCHAIN_LLM_NO_THINK", "true")).lower() not in ("0", "false", "no")
# run before the first request; waits up to loading_max_wait_s, then fails loudly. "" = no wait.
LLM_WAIT_SCRIPT = _get("llm", "wait_script", "LEADCHAIN_LLM_WAIT_SCRIPT", str(ROOT / "tools" / "wait_for_qwen.py"))
if LLM_WAIT_SCRIPT and not os.path.isabs(os.path.expanduser(LLM_WAIT_SCRIPT)):
    LLM_WAIT_SCRIPT = str(ROOT / LLM_WAIT_SCRIPT)
LLM_WAIT_SCRIPT = os.path.expanduser(LLM_WAIT_SCRIPT) if LLM_WAIT_SCRIPT else ""

# Network politeness
USER_AGENT = _get("net", "user_agent", "LEADCHAIN_UA",
                  "LeadChain/1.0 (public-records research tool; respects robots.txt)")
DEFAULT_MIN_INTERVAL = float(_get("net", "min_interval_s", "LEADCHAIN_MIN_INTERVAL", 2.0))
HTTP_TIMEOUT = float(_get("net", "timeout_s", "LEADCHAIN_HTTP_TIMEOUT", 25))
WAYBACK_CDX_CAP = int(_get("net", "wayback_cdx_cap", "LEADCHAIN_WAYBACK_CDX_CAP", 12))

# Optional API tokens (public APIs that offer free keys)
COURTLISTENER_TOKEN = _get("keys", "courtlistener", "COURTLISTENER_TOKEN", "")
OPENCORPORATES_TOKEN = _get("keys", "opencorporates", "OPENCORPORATES_TOKEN", "")
COMPANIES_HOUSE_KEY = _get("keys", "companies_house", "COMPANIES_HOUSE_KEY", "")
YOUTUBE_API_KEY = _get("keys", "youtube", "YOUTUBE_API_KEY", "")

DEFAULT_DEPTH_CAP = int(_get("expand", "depth_cap", "LEADCHAIN_DEPTH", 4))
DEFAULT_BUDGET = int(_get("expand", "budget", "LEADCHAIN_BUDGET", 60))
# username sweeps: at most this many handles, each with this many seconds across all checkers
MAX_HANDLES = int(_get("expand", "max_handles", "LEADCHAIN_MAX_HANDLES", 3))
HANDLE_SECONDS = float(_get("expand", "seconds_per_handle", "LEADCHAIN_HANDLE_SECONDS", 90))

# U8 (usefulness bench): wall-clock limits per run, seconds. A run stops fetching new pages once it has used most of
# its limit (the cut is recorded in the case, so a replay makes the same cut) and prints per-stage timings.
CRIME_TIME_LIMIT = int(_get("time", "crime_s", "LEADCHAIN_CRIME_TIME_LIMIT", 900))
PROSPECT_TIME_LIMIT = int(_get("time", "prospect_s", "LEADCHAIN_PROSPECT_TIME_LIMIT", 300))

# Section D (usefulness bench): the dark-web lead module. OFF by default. It runs only inside the robin-safe
# container (Tor lives there, never in LeadChain), only when darkweb.enabled is true AND the container is present,
# and only after robin_safe/prove_isolation.py passes. Its leads are T4, needs-public-confirm, never verified.
DARKWEB_ENABLED = str(_get("darkweb", "enabled", "LEADCHAIN_DARKWEB", "false")).strip().lower() in ("1", "true", "yes")
ROBIN_SAFE_DIR = ROBIN_DIR  # the robin-safe compose lives with Robin (~/HermesOps/tools/robin)
# R6 (v2): the compose file and service LeadChain runs. Shipped as docker-compose.robin-safe.yml so it never collides
# with Robin's own docker-compose.yml (retest 6: the run looked for service robin-safe in Robin's file)
ROBIN_COMPOSE_NAMES = ("docker-compose.robin-safe.yml", "docker-compose.yml", "compose.yaml", "compose.yml")
ROBIN_SERVICE = os.environ.get("LEADCHAIN_ROBIN_SERVICE", "robin-safe")
DARKWEB_LLM_URL = "http://host.docker.internal:8766/v1"  # the local Qwen, seen from inside the container
