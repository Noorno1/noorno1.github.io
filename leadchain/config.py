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


def _get(section: str, key: str, env: str, default):
    if env in os.environ:
        return os.environ[env]
    return _T.get(section, {}).get(key, default)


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

# Optional API tokens (public APIs that offer free keys)
COURTLISTENER_TOKEN = _get("keys", "courtlistener", "COURTLISTENER_TOKEN", "")
OPENCORPORATES_TOKEN = _get("keys", "opencorporates", "OPENCORPORATES_TOKEN", "")
COMPANIES_HOUSE_KEY = _get("keys", "companies_house", "COMPANIES_HOUSE_KEY", "")

DEFAULT_DEPTH_CAP = int(_get("expand", "depth_cap", "LEADCHAIN_DEPTH", 4))
DEFAULT_BUDGET = int(_get("expand", "budget", "LEADCHAIN_BUDGET", 60))
# username sweeps: at most this many handles, each with this many seconds across all checkers
MAX_HANDLES = int(_get("expand", "max_handles", "LEADCHAIN_MAX_HANDLES", 3))
HANDLE_SECONDS = float(_get("expand", "seconds_per_handle", "LEADCHAIN_HANDLE_SECONDS", 90))
